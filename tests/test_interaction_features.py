"""DIP-52: causal geometry, real file/API wiring and bounded online state."""
from __future__ import annotations

import json
import math
import sys
from dataclasses import FrozenInstanceError, replace
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from src.backend.app import create_app
from src.backend.config import Settings
from src.backend.schemas import JobStatus
from src.vision.detector_tracker import main, track_video
from src.vision.frame_processing import FrameObservation, ObjectObservation, ProcessingCancelled
from src.vision.interaction_features import (
    FEATURE_NAMES, CandidateKey, FeatureConfig, InteractionFeatureExtractor, Keypoint,
    PoseDetection, associate_poses,
)
from src.vision.pose_features import FeatureJSONLWriter, PoseFeatureProcessor, YoloPoseEstimator

INDEX = {name: i for i, name in enumerate(FEATURE_NAMES)}
PERSON_A = (0.0, 0.0, 80.0, 100.0)
PERSON_B = (120.0, 0.0, 200.0, 100.0)
OBJECT = (90.0, 40.0, 110.0, 60.0)


def detection(tid, name, box):
    return ObjectObservation(tid, name, 0.9, tuple(box))


def scene(t=0.0, *, frame_id=None, detections=None, width=200, height=100):
    return FrameObservation("session-1", round(t * 1000) if frame_id is None else frame_id,
                            t, "provided", width, height, tuple(detections if detections is not None else (
                                detection(1, "person", PERSON_A), detection(2, "person", PERSON_B),
                                detection(10, "backpack", OBJECT))))


def pose(box=PERSON_A, wrist_x=80.0, confidence=0.9):
    points = [Keypoint((box[0] + box[2]) / 2, 50.0, 0.9)] * 17
    points[9] = Keypoint(wrist_x, 50.0, confidence)
    points[10] = Keypoint(wrist_x + 2, 50.0, confidence)
    return PoseDetection(tuple(box), tuple(points))


def poses(wrist_x=80.0):
    return (pose(wrist_x=wrist_x), pose(PERSON_B, 120.0))


def candidate(frame, object_id=10, people=(1,)):
    return next(c for c in frame.candidates if c.key == CandidateKey(object_id, people))


def value(row, name):
    return row.values[INDEX[name]]


def valid(row, name):
    return row.mask[INDEX[name]]


def test_stationary_objects_two_participants_geometry_and_warmup():
    extractor = InteractionFeatureExtractor(FeatureConfig(history_s=0.3))
    first = extractor.update(scene(0), poses())
    second = extractor.update(scene(0.1), poses(85))
    third = extractor.update(scene(0.2), poses(90))
    assert {c.key for c in first.candidates} == {CandidateKey(10, (1,)), CandidateKey(10, (2,)), CandidateKey(10, (1, 2))}
    a, b = candidate(first), candidate(second)
    assert value(a, "object_cx") == pytest.approx(0.5)
    assert value(a, "object_cy") == pytest.approx(0.5)
    assert value(a, "object_is_backpack") == 1
    assert value(b, "object_vx") == value(b, "object_vy") == 0
    assert valid(b, "object_vx") and not valid(a, "object_vx")
    assert value(a, "person_a_left_wrist_x") == pytest.approx(0.4)
    assert value(a, "person_a_left_wrist_distance") == pytest.approx(10 / math.hypot(200, 100))
    assert value(b, "person_a_left_wrist_closing_speed") == pytest.approx(50 / math.hypot(200, 100))
    assert value(candidate(first, people=(1, 2)), "has_second_slot") == 1
    assert value(a, "person_b_present") == 0 and not valid(a, "person_b_cx")
    assert "warmup" in a.data_quality and not a.ready
    assert candidate(third).ready and candidate(third).history_count == 3
    assert not any("giver" in n or "receiver" in n or "moving" in n for n in FEATURE_NAMES)


def test_pose_association_is_order_independent_and_never_shares_an_ambiguous_pose():
    config = FeatureConfig()
    people = scene().detections[:2]
    a = associate_poses(people, poses(), config)
    b = associate_poses(people, tuple(reversed(poses())), config)
    assert a == b and [p.track_id for p in a] == [1, 2]
    duplicate = associate_poses(people, (pose(), pose(), pose(PERSON_B, 120)), config)
    assert duplicate[0].data_quality == ("ambiguous_pose_match",)
    assert duplicate[0].keypoints == () and duplicate[1].keypoints
    overlapping = (detection(1, "person", PERSON_A), detection(2, "person", PERSON_A))
    assert all(p.data_quality == ("ambiguous_pose_match",) for p in associate_poses(overlapping, (pose(),), config))


def test_zero_contact_distance_is_valid_but_hidden_wrist_is_masked():
    points = list(pose(wrist_x=100).keypoints)
    points[10] = Keypoint(102, 50, 0.1)
    output = InteractionFeatureExtractor().update(scene(), (PoseDetection(PERSON_A, tuple(points)), poses()[1]))
    row = candidate(output)
    assert value(row, "person_a_left_wrist_distance") == 0 and valid(row, "person_a_left_wrist_distance")
    assert value(row, "person_a_right_wrist_distance") == 0 and not valid(row, "person_a_right_wrist_distance")
    assert not valid(row, "person_a_right_wrist_x")
    assert value(row, "person_a_right_wrist_confidence") == pytest.approx(0.1)
    assert valid(row, "person_a_right_wrist_confidence")


def test_missing_pose_and_poor_visibility_are_explicit():
    missing = InteractionFeatureExtractor().update(scene(), ())
    assert {"missing_pose", "poor_visibility"}.issubset(candidate(missing).data_quality)
    assert not valid(candidate(missing), "person_a_left_wrist_x")
    hidden = InteractionFeatureExtractor().update(scene(), (pose(confidence=0.1), poses()[1]))
    assert "poor_visibility" in candidate(hidden).data_quality
    assert not candidate(hidden).ready


def test_missing_detection_emits_masked_history_then_expires():
    extractor = InteractionFeatureExtractor(FeatureConfig(history_s=0.3))
    before = extractor.update(scene(), poses())
    missing = extractor.update(scene(0.1, detections=scene().detections[:2]), poses())
    row = candidate(missing)
    assert {"missing_detection", "inactive_candidate"}.issubset(row.data_quality)
    assert value(row, "object_present") == 0 and valid(row, "object_present")
    assert not valid(row, "object_cx") and not row.ready
    assert candidate(before).object_class == "backpack"
    extractor.update(scene(0.5, detections=[]), ())
    assert extractor.state_size["candidates"] == 0


def test_unassociated_objects_do_not_receive_invented_ids():
    observation = scene(detections=[detection(1, "person", PERSON_A), detection(None, "backpack", OBJECT)])
    output = InteractionFeatureExtractor().update(observation, (pose(),))
    assert output.candidates == () and "unassociated_detection" in output.data_quality
    assert observation.detections[-1].track_id is None


@pytest.mark.parametrize("fps,expected", [(30, 10), (12, 10), (5, 5)])
def test_causal_sampling_uses_current_frames_without_upsampling(fps, expected):
    extractor = InteractionFeatureExtractor()
    out = [f for i in range(fps) if (f := extractor.update(scene(i / fps, frame_id=i), poses())) is not None]
    assert len(out) == expected
    assert all(f.timestamp_s == pytest.approx(f.frame_id / fps) for f in out)
    assert [f.frame_id for f in out] == sorted({f.frame_id for f in out})


def test_non_multiple_input_fps_does_not_reenter_warmup_after_a_full_window():
    extractor = InteractionFeatureExtractor()
    warmed = False
    for i in range(100):
        output = extractor.update(scene(i / 12, frame_id=i), poses())
        if output is not None:
            row = candidate(output)
            if row.history_count == 30:
                warmed = True
            if warmed:
                assert row.ready and "warmup" not in row.data_quality
    assert warmed


def test_sustained_low_input_fps_is_sparse_history_rather_than_perpetual_warmup():
    extractor = InteractionFeatureExtractor(FeatureConfig(history_s=0.3))
    for i in range(10):
        output = extractor.update(scene(i / 5, frame_id=i), poses())
    row = candidate(output)
    assert "sparse_history" in row.data_quality and "warmup" not in row.data_quality
    assert not row.ready


def test_future_replacement_duration_and_input_order_do_not_change_prefix_or_windows():
    left, right = InteractionFeatureExtractor(), InteractionFeatureExtractor()
    out_left, out_right = [], []
    for i in range(40):
        observation = scene(i / 10, frame_id=i)
        out_left.append(left.update(observation, poses()).to_dict())
        out_right.append(right.update(replace(observation, detections=tuple(reversed(observation.detections))),
                                      tuple(reversed(poses()))).to_dict())
    window = left.window(CandidateKey(10, (1, 2)))
    saved_values = window.values
    for i in range(40, 80):
        left.update(scene(i / 10, frame_id=i), poses(100))
    for i in range(40, 45):
        right.update(scene(i / 10, frame_id=i, detections=[]), ())
    assert out_left == out_right
    assert window.values == saved_values and window.ready
    array, mask = window.as_arrays()
    array[:] = -999
    assert window.values == saved_values and mask.shape == (30, len(FEATURE_NAMES))
    with pytest.raises(FrozenInstanceError):
        window.ready = False


def test_windows_pad_only_the_unobserved_past():
    extractor = InteractionFeatureExtractor(FeatureConfig(history_s=0.3))
    extractor.update(scene(), poses())
    window = extractor.window(CandidateKey(10, (1,)))
    assert window.timestamps_s == (None, None, 0)
    assert window.frame_ids == (None, None, 0)
    assert not any(window.mask[0]) and not any(window.values[0])
    assert not window.ready


@pytest.mark.parametrize("reason", ["gap", "resolution"])
def test_time_or_resolution_discontinuity_clears_motion_history(reason):
    extractor = InteractionFeatureExtractor(FeatureConfig(history_s=0.3))
    for t in (0, 0.1, 0.2):
        assert extractor.update(scene(t), poses())
    obs = scene(2) if reason == "gap" else scene(0.3, width=400, height=200)
    output = extractor.update(obs, poses())
    row = candidate(output)
    assert ("time_gap" if reason == "gap" else "resolution_change") in row.data_quality
    assert row.history_count == 1 and not row.ready and not valid(row, "object_vx")


def test_possible_id_switch_starts_new_history_and_can_recover():
    extractor = InteractionFeatureExtractor(FeatureConfig(history_s=0.3))
    extractor.update(scene(), poses())
    updated = (*scene().detections[:2], detection(11, "backpack", OBJECT))
    first = extractor.update(scene(0.1, detections=updated), poses())
    new = candidate(first, object_id=11)
    assert "possible_id_switch" in new.data_quality and new.history_count == 1
    assert "missing_detection" in candidate(first, object_id=10).data_quality
    for i in range(2, 12):
        output = extractor.update(scene(i / 10, detections=updated), poses())
    recovered = candidate(output, object_id=11)
    assert recovered.ready and "possible_id_switch" not in recovered.data_quality
    assert "identity_history" not in recovered.data_quality


def test_class_change_and_same_id_jump_are_not_smoothed_with_future_votes():
    extractor = InteractionFeatureExtractor()
    extractor.update(scene(), poses())
    new = (detection(1, "person", PERSON_B), detection(10, "suitcase", OBJECT))
    output = extractor.update(scene(0.1, detections=new), (pose(PERSON_B, 120),))
    row = candidate(output)
    assert "possible_id_switch" in row.data_quality and row.history_count == 1
    assert row.object_class == "suitcase" and value(row, "object_is_suitcase") == 1
    assert not valid(row, "person_a_vx")


def test_state_is_bounded_with_track_churn_many_candidates_and_long_empty_periods():
    config = FeatureConfig(history_s=0.3, max_candidates=5, max_tracks=12)
    extractor = InteractionFeatureExtractor(config)
    for i in range(120):
        people = [detection(i * 100 + j, "person", PERSON_A) for j in range(1, 9)]
        objects = [detection(i * 100 + j, "backpack", OBJECT) for j in range(10, 20)]
        output = extractor.update(scene(i / 10, frame_id=i, detections=people + objects), (pose(),))
        assert extractor.state_size["tracks"] <= 12
        assert extractor.state_size["candidates"] <= 5 and extractor.state_size["rows"] <= 15
        assert "track_limit" in output.data_quality and "candidate_limit" in output.data_quality
        assert all(not c.ready for c in output.candidates)
    for i in range(120, 140):
        extractor.update(scene(i / 10, frame_id=i, detections=[]), ())
    assert extractor.state_size == {"tracks": 0, "candidates": 0, "rows": 0}


@pytest.mark.parametrize("bad", [
    scene(0), scene(0.1, frame_id=0), scene(float("nan"), frame_id=1),
    replace(scene(0.1), source_id="another-session"),
    replace(scene(0.1), source_id=""),
    scene(0.1, detections=[detection(1, "person", PERSON_A), detection(1, "backpack", OBJECT)]),
])
def test_invalid_observations_are_rejected_without_advancing_state(bad):
    extractor = InteractionFeatureExtractor()
    extractor.update(scene(), poses())
    with pytest.raises(ValueError):
        extractor.update(bad, poses())
    assert extractor.update(scene(0.1, frame_id=1), poses()) is not None


def test_malformed_keypoints_are_rejected_before_mutation():
    extractor = InteractionFeatureExtractor()
    with pytest.raises(ValueError, match="COCO-17"):
        extractor.update(scene(), (PoseDetection(PERSON_A, (Keypoint(0, 0, 1),)),))
    with pytest.raises(ValueError, match="COCO-17"):
        extractor.update(scene(), (replace(pose(), keypoints=(Keypoint(float("nan"), 0, 1),) * 17),))
    assert extractor.update(scene(), poses())


@pytest.mark.parametrize("options", [{"sample_hz": float("nan")}, {"sample_hz": 1000},
                                     {"history_s": 100}, {"max_candidates": 0},
                                     {"max_tracks": True}, {"keypoint_confidence": 0},
                                     {"target_classes": ["person"]}, {"target_classes": "backpack"},
                                     {"target_classes": ["PERSON"]}, {"target_classes": [" "]}])
def test_invalid_configuration_rejected(options):
    with pytest.raises(ValueError):
        FeatureConfig(**options)


@pytest.fixture
def models(monkeypatch):
    class Boxes:
        id = np.array([1, 2, 10])
        xyxy = np.array([PERSON_A, PERSON_B, OBJECT])
        cls = np.array([0, 0, 24])
        conf = np.array([0.9, 0.9, 0.9])

        def __len__(self):
            return len(self.xyxy)

    class Model:
        names = {0: "person", 24: "backpack"}
        instances = []

        def __init__(self, path):
            self.task = "pose" if "pose" in str(path) else "detect"
            self.calls = []
            self.instances.append(self)

        def track(self, *, source, **kwargs):
            assert self.task == "detect" and isinstance(source, np.ndarray)
            assert kwargs["stream"] is False and kwargs["persist"] is True
            self.calls.append(source.copy())
            return [SimpleNamespace(boxes=Boxes(), names=self.names)]

        def predict(self, *, source, **kwargs):
            assert self.task == "pose" and isinstance(source, np.ndarray) and kwargs["stream"] is False
            self.calls.append(source.copy())
            raw = poses()
            boxes = SimpleNamespace(xyxy=np.array([p.box_xyxy for p in raw]))
            boxes = type("PoseBoxes", (), {"xyxy": boxes.xyxy, "__len__": lambda _: 2})()
            keypoints = SimpleNamespace(xy=np.array([[(k.x, k.y) for k in p.keypoints] for p in raw]),
                                        conf=np.array([[k.confidence for k in p.keypoints] for p in raw]))
            return [SimpleNamespace(boxes=boxes, keypoints=keypoints)]

    monkeypatch.setitem(sys.modules, "ultralytics", SimpleNamespace(YOLO=Model))
    return Model


@pytest.fixture
def video(tmp_path):
    path = tmp_path / "scene.avi"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 10, (200, 100))
    assert writer.isOpened()
    for i in range(40):
        writer.write(np.full((100, 200, 3), 40 + i, np.uint8))
    writer.release()
    return path


def test_file_callback_runs_before_next_read_and_matches_direct_camera_processor(models, video, monkeypatch):
    real_capture = cv2.VideoCapture
    captures = []

    class Capture:
        def __init__(self, *args):
            self.cap = real_capture(*args)
            self.reads = 0
            captures.append(self)

        def read(self):
            self.reads += 1
            return self.cap.read()

        def __getattr__(self, name):
            return getattr(self.cap, name)

    monkeypatch.setattr(cv2, "VideoCapture", Capture)
    file_frames = []

    def receive(frame):
        assert captures[0].reads == frame.frame_id + 1
        file_frames.append(frame)

    observations = []
    result = track_video(video, source_id="session-1", on_features=receive, on_observation=observations.append)
    camera = PoseFeatureProcessor()
    direct = []
    for model in models.instances:
        if model.task == "detect":
            images = model.calls
    for image, observation in zip(images, observations, strict=True):
        direct.append(camera.process(image, observation))
    assert file_frames == direct and len(file_frames) == 40
    assert result["frames"] == 40 and [t["id"] for t in result["tracks"]] == [1, 2, 10]
    assert candidate(file_frames[-1]).ready


def test_pose_inference_is_sampled_and_optional(models):
    processor = PoseFeatureProcessor()
    for i in range(30):
        processor.process(np.zeros((100, 200, 3), np.uint8), scene(i / 30, frame_id=i))
    assert len(models.instances[0].calls) == 10
    with pytest.raises(ValueError, match="original"):
        processor.process(np.zeros((50, 100, 3), np.uint8), scene(1, frame_id=30))
    with pytest.raises(ValueError, match="pose weights"):
        YoloPoseEstimator("yolo11n.pt")


def test_features_preserve_case_insensitive_class_selection(models, video):
    seen = []
    result = track_video(video, classes=["Person", "Backpack"], on_features=seen.append,
                         feature_settings={"target_classes": ["BACKPACK"]})
    assert result["frames"] == 40 and len(seen) == 40
    assert candidate(seen[-1]).object_class == "backpack"


def test_cli_writes_complete_versioned_cache_and_keeps_reports(models, video, tmp_path):
    path = tmp_path / "features.jsonl"
    report = tmp_path / "tracks.json"
    main([str(video), "--features-out", str(path), "--out", str(report), "--source-id", "session-1"])
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert rows[0]["schema_version"] == "interaction-v1" and rows[0]["feature_names"] == list(FEATURE_NAMES)
    assert rows[0]["handover_target"].startswith("receiver_first_contact")
    assert rows[-1] == {"record_type": "end", "complete": True, "feature_frames": 40}
    assert len(rows[1:-1]) == 40 and len(rows[-2]["candidates"]) == 3
    assert json.loads(report.read_text())["frames"] == 40
    models.instances.clear()
    track_video(video)
    assert [m.task for m in models.instances] == ["detect"]


def test_cancelled_cache_is_partial_and_never_marked_complete(models, video, tmp_path):
    path = tmp_path / "partial.jsonl"
    with pytest.raises(ProcessingCancelled):
        with FeatureJSONLWriter(path) as writer:
            track_video(video, on_features=writer.write, should_stop=lambda: writer.frames >= 3)
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert len(rows) == 4 and not any(r["record_type"] == "end" for r in rows)


def test_real_file_pipeline_api_exports_features_and_preserves_results(models, video, tmp_path):
    app = create_app(Settings(data_dir=tmp_path / "api", processor="pipeline"))
    with TestClient(app) as client:
        response = client.post("/api/jobs", files={"video": ("scene.avi", video.read_bytes(), "video/x-msvideo")},
                               data={"settings": json.dumps({"classes": ["person", "backpack"],
                                                              "features": {"enabled": True}})})
        assert response.status_code == 201, response.text
        job_id = response.json()["id"]
        job = app.state.manager.wait(job_id)
        assert job.status == JobStatus.done, job.error
        cache = client.get(f"/api/jobs/{job_id}/features")
        assert cache.status_code == 200 and "application/x-ndjson" in cache.headers["content-type"]
        rows = [json.loads(line) for line in cache.text.splitlines()]
        assert rows[-1]["complete"] is True and rows[-2]["candidates"][0]["ready"]
        assert client.get(f"/api/jobs/{job_id}/tracks").json()["tracks"][0]["boxes"][0] == [0, 0, 0, 80, 100]
        assert client.get(f"/api/jobs/{job_id}/report.json").status_code == 200
        assert client.get(f"/api/jobs/{job_id}/report.csv").status_code == 200
        assert job.settings.features.enabled


@pytest.mark.parametrize("options", [
    {"classes": ["person"], "features": {"enabled": True}},
    {"classes": ["person", "backpack"], "backend": "mog2", "features": {"enabled": True}},
    {"features": {"pose_model": "yolo11n.pt"}},
    {"features": {"sample_hz": 1000}},
    {"features": {"history_s": 100}},
])
def test_invalid_feature_requests_fail_before_creating_a_job(tmp_path, video, options):
    app = create_app(Settings(data_dir=tmp_path / "api", processor="pipeline"))
    with TestClient(app) as client:
        response = client.post("/api/jobs", files={"video": ("scene.avi", video.read_bytes(), "video/x-msvideo")},
                               data={"settings": json.dumps(options)})
        assert response.status_code == 422 and client.get("/api/jobs").json()["jobs"] == []


def test_stub_does_not_pretend_to_extract_features_and_absent_cache_is_404(tmp_path, video):
    app = create_app(Settings(data_dir=tmp_path / "api", processor="stub"))
    with TestClient(app) as client:
        response = client.post("/api/jobs", files={"video": ("scene.avi", video.read_bytes(), "video/x-msvideo")},
                               data={"settings": json.dumps({"classes": ["person", "backpack"],
                                                              "features": {"enabled": True}})})
        assert response.status_code == 422 and "pipeline" in response.json()["detail"]
        job_id = client.post("/api/jobs", files={"video": ("scene.avi", video.read_bytes(), "video/x-msvideo")}).json()["id"]
        app.state.manager.wait(job_id)
        assert client.get(f"/api/jobs/{job_id}/features").status_code == 404
        assert client.get("/api/jobs/missing/features").status_code == 404
