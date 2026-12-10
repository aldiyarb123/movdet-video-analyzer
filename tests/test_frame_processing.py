"""DIP-49: causal observations, cancellation and existing API/report compatibility.

The model boundary is controlled; video decoding, motion filtering, extraction
and the API run normally. Real-model smoke checks are documented separately.
"""
from __future__ import annotations

import json
import sys
from dataclasses import FrozenInstanceError
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from src.backend.app import create_app
from src.backend.config import Settings
from src.backend.jobs import JobManager
from src.backend.schemas import AnalysisSettings, JobStatus
from src.vision import frame_processing
from src.vision.detector_tracker import TrackAccumulator, track_video
from src.vision.frame_processing import ProcessingCancelled, VideoFrames, YoloFrameProcessor
from src.vision.pipeline import run_pipeline


class Boxes:
    def __init__(self, ids, boxes, classes):
        self.id = np.array(ids) if ids is not None else None
        self.xyxy = np.array(boxes, dtype=float)
        self.cls = np.array(classes)
        self.conf = np.full(len(boxes), 0.9)

    def __len__(self):
        return len(self.xyxy)


@pytest.fixture
def fake_yolo(monkeypatch):
    """Stateful detector: a moving person, a stationary bag, and later class changes."""
    class Model:
        names = {0: "person", 24: "backpack", 28: "suitcase"}
        instances = []

        def __init__(self, _):
            self.calls = []
            self.instances.append(self)

        def track(self, *, source, **kwargs):
            assert isinstance(source, np.ndarray), "The model must receive one decoded frame"
            assert kwargs["persist"] is True and kwargs["stream"] is False
            index = len(self.calls)
            self.calls.append(source.copy())
            marker = int(source[0, 0, 0])
            ids = None if marker == 0 else [1, 2]
            bag_class = 28 if marker > 200 else 24
            boxes = Boxes(ids, [[10 + 2 * index, 40, 25 + 2 * index, 70], [80, 20, 105, 45]],
                          [0, bag_class])
            return [SimpleNamespace(boxes=boxes, names=self.names)]

    monkeypatch.setitem(sys.modules, "ultralytics", SimpleNamespace(YOLO=Model))
    return Model


@pytest.fixture
def make_video(tmp_path):
    def make(name="scene", markers=(40,) * 20):
        path = tmp_path / f"{name}.avi"
        writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 10, (128, 96))
        assert writer.isOpened()
        for marker in markers:
            writer.write(np.full((96, 128, 3), marker, dtype=np.uint8))
        writer.release()
        return path
    return make


def watch_captures(monkeypatch):
    real_capture = cv2.VideoCapture
    opened = []

    class Capture:
        def __init__(self, *args):
            self.cap = real_capture(*args)
            self.reads = 0
            self.released = False
            opened.append(self)

        def read(self):
            self.reads += 1
            return self.cap.read()

        def release(self):
            self.released = True
            self.cap.release()

        def __getattr__(self, name):
            return getattr(self.cap, name)

    monkeypatch.setattr(cv2, "VideoCapture", Capture)
    return opened


def test_changed_future_and_duration_do_not_change_shared_prefix(fake_yolo, make_video):
    a = make_video("a", (40, 40, 40, 240, 240, 240, 240, 240))
    b = make_video("b", (40, 40, 40, 100, 100))
    first, second = [], []
    snapshots = []

    def observe(observation):
        first.append(observation)
        snapshots.append(observation.to_dict())

    result_a = track_video(a, source_id="same-session", on_observation=observe, min_detections=1)
    result_b = track_video(b, source_id="same-session", on_observation=second.append, min_detections=1)
    assert first[:3] == second[:3]
    assert first[-1].detections != second[-1].detections
    assert result_a["tracks"][1]["class"] != result_b["tracks"][1]["class"]
    assert [o.to_dict() for o in first] == snapshots, "Later processing must not rewrite old observations"
    with pytest.raises(FrozenInstanceError):
        first[0].detections[0].track_id = 99


def test_observer_runs_before_next_read_and_sees_short_stationary_tracks(fake_yolo, make_video, monkeypatch):
    path = make_video(markers=(40,) * 4)
    captures = watch_captures(monkeypatch)
    seen = []

    def observe(o):
        assert captures[0].reads == o.frame_id + 1, "No future frame may be decoded before this callback"
        seen.append(o)

    result = track_video(path, on_observation=observe, min_detections=10)
    assert result["tracks"] == []  # only the legacy consumer drops short tracks
    assert len(seen) == 4
    assert [o.frame_id for o in seen] == [0, 1, 2, 3]
    assert [o.timestamp_s for o in seen] == pytest.approx([0, 0.1, 0.2, 0.3])
    assert all(o.width == 128 and o.height == 96 for o in seen)
    assert all(any(d.class_name == "backpack" for d in o.detections) for o in seen)
    assert captures[0].released


def test_unassociated_detections_are_kept_without_inventing_track_ids(fake_yolo):
    processor = YoloFrameProcessor("camera-1")
    first = processor.process(np.zeros((96, 128, 3), np.uint8), frame_id=0, timestamp_s=0)
    assert len(first.detections) == 2 and all(d.track_id is None for d in first.detections)
    acc = TrackAccumulator()
    acc.consume(first)
    assert acc.tracks() == []
    second = processor.process(np.full((96, 128, 3), 40, np.uint8), frame_id=1, timestamp_s=0.1)
    acc.consume(second)
    assert [t["id"] for t in acc.tracks()] == [1, 2]
    assert all(t["frames"] == [1] for t in acc.tracks())


@pytest.mark.parametrize("frame_id,timestamp", [(-1, 1), (0, 1), (1.5, 1), (1, 0), (1, -1), (1, float("nan"))])
def test_invalid_order_rejected_before_tracker_update(fake_yolo, frame_id, timestamp):
    processor = YoloFrameProcessor("camera-1")
    image = np.zeros((96, 128, 3), np.uint8)
    processor.process(image, frame_id=0, timestamp_s=0)
    with pytest.raises(ValueError):
        processor.process(image, frame_id=frame_id, timestamp_s=timestamp)
    assert len(fake_yolo.instances[0].calls) == 1


def test_empty_frame_with_no_detections_still_has_time_and_size(fake_yolo):
    processor = YoloFrameProcessor("empty-scene")
    processor._yolo.track = lambda **_: [SimpleNamespace(boxes=None)]
    result = processor.process(np.zeros((96, 128, 3), np.uint8), frame_id=3, timestamp_s=0.3)
    assert result.detections == ()
    assert result.frame_id == 3 and result.timestamp_s == 0.3 and result.width == 128


@pytest.mark.parametrize("stop_after", [0, 3])
def test_cancel_before_or_during_processing_releases_decoder(fake_yolo, make_video, monkeypatch, stop_after):
    path = make_video()
    captures = watch_captures(monkeypatch)
    seen, progress = [], []
    with pytest.raises(ProcessingCancelled):
        track_video(path, on_observation=seen.append, progress=progress.append,
                    should_stop=lambda: len(seen) >= stop_after)
    assert len(seen) == stop_after
    assert 1.0 not in progress
    assert all(cap.released for cap in captures)
    if stop_after == 0:
        assert not fake_yolo.instances and not captures
    else:
        assert captures[0].reads == stop_after


def test_consumer_error_releases_decoder(fake_yolo, make_video, monkeypatch):
    path = make_video()
    captures = watch_captures(monkeypatch)

    def fail(_):
        raise RuntimeError("consumer failed")

    with pytest.raises(RuntimeError, match="consumer failed"):
        track_video(path, on_observation=fail)
    assert captures[0].released and captures[0].reads == 1


@pytest.mark.parametrize("kind", ["missing", "invalid"])
def test_bad_input_rejected_without_loading_model(fake_yolo, tmp_path, kind):
    path = tmp_path / "bad.mp4"
    if kind == "invalid":
        path.write_bytes(b"this is not a video")
    with pytest.raises(ValueError, match="Cannot open video|No frames could be decoded"):
        track_video(path)
    assert not fake_yolo.instances


@pytest.mark.parametrize("fps,pts,expected", [
    (10, [0, 0, float("nan"), 300], [0, 0.1, 0.2, 0.3]),
    (0, [0, 40, 80], [0, 0.04, 0.08]),
])
def test_reader_clock_uses_current_pts_or_explicit_fps_fallback(monkeypatch, fps, pts, expected):
    cap = SimpleNamespace(index=-1, released=False)
    cap.isOpened = lambda: True

    def read():
        cap.index += 1
        return (True, np.zeros((2, 2, 3), np.uint8)) if cap.index < len(pts) else (False, None)

    cap.read = read
    cap.get = lambda prop: {cv2.CAP_PROP_FPS: fps, cv2.CAP_PROP_FRAME_COUNT: len(pts),
                            cv2.CAP_PROP_POS_MSEC: pts[min(cap.index, len(pts) - 1)]}[prop]
    cap.release = lambda: setattr(cap, "released", True)
    monkeypatch.setattr(cv2, "VideoCapture", lambda _: cap)
    result = []
    with VideoFrames("clock-test.avi") as reader:
        while (frame := reader.read()) is not None:
            result.append(frame)
    assert [f.timestamp_s for f in result] == pytest.approx(expected)
    if fps:
        assert [f.timestamp_source for f in result] == ["pts", "fps", "fps", "pts"]
    assert cap.released


def test_unusable_clock_fails_explicitly_and_releases(monkeypatch):
    cap = SimpleNamespace(released=False)
    cap.isOpened = lambda: True
    cap.get = lambda _: 0
    cap.read = lambda: (True, np.zeros((2, 2, 3), np.uint8))
    cap.release = lambda: setattr(cap, "released", True)
    monkeypatch.setattr(cv2, "VideoCapture", lambda _: cap)
    with pytest.raises(ValueError, match="timestamp"):
        with VideoFrames("no-clock.avi") as reader:
            reader.read()
            reader.read()
    assert cap.released


def test_pipeline_observations_precede_motion_filter_and_extraction(fake_yolo, make_video, tmp_path):
    seen = []
    result = run_pipeline(make_video(), tmp_path / "output", {"classes": ["person", "backpack"]},
                          on_observation=seen.append)
    person, backpack = result["tracks"]
    assert len(seen) == result["frames"] == 20
    assert person["moving"] and person["crops"] and person["clip"]
    assert not backpack["moving"] and not backpack["crops"] and backpack["clip"] is None
    assert all(any(d.track_id == backpack["id"] for d in o.detections) for o in seen)
    assert "moving" not in seen[0].to_dict()["detections"][0]
    assert json.loads((tmp_path / "output/report.json").read_text())["tracks"]


def test_real_pipeline_keeps_existing_api_boxes_exports_and_artefacts(fake_yolo, make_video, tmp_path):
    path = make_video()
    app = create_app(Settings(data_dir=tmp_path / "api", processor="pipeline"))
    with TestClient(app) as client:
        response = client.post("/api/jobs", files={"video": ("scene.avi", path.read_bytes(), "video/x-msvideo")},
                               data={"settings": json.dumps({"classes": ["person", "backpack"]})})
        assert response.status_code == 201
        job_id = response.json()["id"]
        assert app.state.manager.wait(job_id).status == JobStatus.done
        tracks = client.get(f"/api/jobs/{job_id}/tracks").json()
        assert tracks["frames"] == 20 and tracks["fps"] == 10 and tracks["width"] == 128
        assert tracks["tracks"][0]["boxes"][3] == [3, 16, 40, 15, 30]
        assert [t["class"] for t in tracks["tracks"]] == ["person", "backpack"]
        moving = client.get(f"/api/jobs/{job_id}/tracks?moving_only=true").json()["tracks"]
        assert [t["id"] for t in moving] == [1]
        report = client.get(f"/api/jobs/{job_id}/report.json").json()
        assert len(report["tracks"]) == 2 and report["tracks"][1]["moving"] is False
        assert client.get(f"/api/jobs/{job_id}/report.csv").text.startswith("job_id,track_id")
        crop = client.get(f"/api/jobs/{job_id}/tracks/1/crop")
        assert crop.status_code == 200 and cv2.imdecode(np.frombuffer(crop.content, np.uint8), 1) is not None
        assert client.get(f"/api/jobs/{job_id}/tracks/1/clip").status_code == 200
        assert client.get(f"/api/jobs/{job_id}/tracks/2/clip").status_code == 404


def test_worker_records_processing_cancellation_as_cancelled(tmp_path, make_video):
    path = make_video()

    def cancelled(*_):
        raise ProcessingCancelled()

    manager = JobManager(tmp_path / "jobs-test", cancelled)
    try:
        job = manager.create(path, path.name, AnalysisSettings())
        assert manager.wait(job.id).status == JobStatus.cancelled
        assert manager.get(job.id).error is None
    finally:
        manager.shutdown()


def test_mog2_does_not_masquerade_as_stationary_object_observations(make_video, tmp_path):
    with pytest.raises(ValueError, match="backend=yolo"):
        run_pipeline(make_video(), tmp_path / "baseline", {"backend": "mog2"}, on_observation=lambda _: None)
