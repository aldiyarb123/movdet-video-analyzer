"""DIP-80: recovery under capture, decoding and queue failures.

Real backend components; only the camera device and the YOLO detector are
controlled (fakes from tests/test_cameras.py and tests/test_frame_processing.py).
"""
from __future__ import annotations

import json
import re

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from test_frame_processing import fake_yolo  # noqa: F401  (fixture)
from src.backend.app import create_app
from src.backend.config import Settings
from src.backend.schemas import JobStatus
from src.vision import frame_processing
from src.vision.detector_tracker import track_video
from src.vision.frame_processing import InputVideoTruncated, check_complete

CLASSES = {"classes": ["person", "backpack"]}  # the classes fake_yolo knows
TRUNCATED = re.compile(r"^InputVideoTruncated: Input video is truncated or corrupt: decoded (\d+) of 50 frames$")


def write_video(path, frames, fourcc="MJPG"):
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*fourcc), 10, (128, 96))
    assert writer.isOpened()
    for i in range(frames):
        writer.write(np.full((96, 128, 3), 40 + i % 100, np.uint8))
    writer.release()
    return path


def cut(path, keep=0.5):
    data = path.read_bytes()
    return data[:int(len(data) * keep)]


# --------------------------------------------------------------------------- A1: truncation rule
@pytest.mark.parametrize("decoded,declared,flagged", [
    (95, 100, False), (94, 100, True),      # tolerance max(5, 5 %) = 5
    (45, 50, False), (44, 50, True),        # small files: the 5-frame floor applies
    (190, 200, False), (189, 200, True),    # 5 % of 200 = 10
    (310, 300, False),                      # decoding more than declared is never truncation
])
def test_truncation_tolerance_is_max_5_frames_or_5_percent(decoded, declared, flagged):
    if flagged:
        with pytest.raises(InputVideoTruncated, match=f"decoded {decoded} of {declared} frames") as info:
            check_complete(decoded, declared)
        assert (info.value.frames_decoded, info.value.frames_declared) == (decoded, declared)
    else:
        check_complete(decoded, declared)


@pytest.mark.parametrize("declared", [None, 0])
def test_unknown_declared_count_is_never_truncation(declared):
    check_complete(0, declared)
    check_complete(3, declared)


def test_truncated_avi_job_fails_with_reason_and_counts(fake_yolo, tmp_path):
    data = cut(write_video(tmp_path / "source.avi", 50))
    app = create_app(Settings(data_dir=tmp_path / "api", processor="pipeline"))
    with TestClient(app) as client:
        response = client.post("/api/jobs", files={"video": ("cut.avi", data, "video/x-msvideo")},
                               data={"settings": json.dumps(CLASSES)})
        assert response.status_code == 201  # the first frames decode, so upload validation accepts it
        job_id = response.json()["id"]
        assert app.state.manager.wait(job_id).status == JobStatus.failed
        job = client.get(f"/api/jobs/{job_id}").json()
        match = TRUNCATED.match(job["error"])
        assert match, job["error"]
        assert job["frames_decoded"] == int(match.group(1)) < 45 and job["frames_declared"] == 50
        assert client.get(f"/api/jobs/{job_id}/tracks").status_code != 200  # no results for a partial file
        assert client.get("/api/health").status_code == 200


@pytest.mark.parametrize("name,fourcc", [("intact.avi", "MJPG"), ("intact.mp4", "mp4v")])
def test_intact_videos_are_not_flagged_and_record_counts(fake_yolo, tmp_path, name, fourcc):
    path = write_video(tmp_path / name, 30, fourcc)
    app = create_app(Settings(data_dir=tmp_path / "api", processor="pipeline"))
    with TestClient(app) as client:
        response = client.post("/api/jobs", files={"video": (name, path.read_bytes(), "video/mp4")},
                               data={"settings": json.dumps(CLASSES)})
        job_id = response.json()["id"]
        assert app.state.manager.wait(job_id).status == JobStatus.done
        job = client.get(f"/api/jobs/{job_id}").json()
        assert job["frames_decoded"] == job["frames_declared"] == 30 and job["error"] is None
        stored = json.loads((tmp_path / "api" / "jobs" / job_id / "output" / "tracks.json").read_text())
        assert stored["frames_decoded"] == stored["frames_declared"] == 30


def test_declared_count_off_by_less_than_tolerance_is_not_flagged(fake_yolo, tmp_path, monkeypatch):
    path = write_video(tmp_path / "vfr.avi", 30)
    original = frame_processing.VideoFrames.__enter__

    def inexact(self):  # phone VFR containers often over-report the frame count slightly
        result = original(self)
        self.total = 34  # 30 decoded, tolerance max(5, 1.7) = 5
        return result

    monkeypatch.setattr(frame_processing.VideoFrames, "__enter__", inexact)
    result = track_video(path, classes=CLASSES["classes"])
    assert result["frames_decoded"] == 30 and result["frames_declared"] == 34


def test_unknown_container_count_is_not_flagged_and_recorded_as_null(fake_yolo, tmp_path, monkeypatch):
    path = write_video(tmp_path / "stream.avi", 12)
    original = frame_processing.VideoFrames.__enter__

    def unknown(self):
        result = original(self)
        self.total = 0  # VideoFrames reports 0 when CAP_PROP_FRAME_COUNT is missing or not finite
        return result

    monkeypatch.setattr(frame_processing.VideoFrames, "__enter__", unknown)
    result = track_video(path, classes=CLASSES["classes"])
    assert result["frames_decoded"] == 12 and result["frames_declared"] is None


# --------------------------------------------------------------------------- B: DIP-63 report rendering
def test_aa_final_renders_null_controls_as_not_run():
    from src.evaluation.aa_final import control_label
    assert [control_label(v) for v in (True, False, None)] == ["PASS", "FAIL", "NOT RUN"]
    assert control_label(0) == "NOT RUN"  # only real booleans count as a result
