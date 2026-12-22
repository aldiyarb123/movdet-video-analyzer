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


# --------------------------------------------------------------------------- the fault-injection suite
from src.evaluation import aa_final, failure_controls as fc  # noqa: E402
from test_aa_final import diagnostic_artifacts_only_in_tests, pipeline, results  # noqa: E402,F401  (fixtures + helper)
from test_cameras import fake_worker  # noqa: E402

REQUIRED = {"scenario", "expected", "observed", "passed", "evidence"}  # aa_final's contract
EVIDENCE = {"test", "command", "run_id", "timestamp", "git_commit"}


@pytest.fixture(scope="module")
def suite(tmp_path_factory):
    """One real run of every scenario; the per-scenario tests below inspect its records."""
    run = fc.run_all(command="pytest tests/test_failure_recovery.py")
    evidence_dir = tmp_path_factory.mktemp("evidence")
    fc.write_outputs(run, None, evidence_dir)
    return run, {r["scenario"]: r for r in run["records"]}, evidence_dir


def failed_checks(record):
    return [c for c in record["checks"] if not c["passed"]]


def test_camera_disconnect_recovers(suite):
    r = suite[1]["camera disconnect during live processing"]
    assert r["passed"], failed_checks(r)
    m = r["measurements"]
    assert m["recovered_connection_id"] == 2 and m["old_connection_frames_after_recovery"] == 0
    assert "reconnecting(source_unavailable)" in m["status_sequence"] and m["recovery_s"] <= 3.0


def test_camera_disconnect_with_the_dip56_fakes():
    """The same control with FakeCapture('reconnect') from tests/test_cameras.py."""
    r = fc.camera_disconnect({}, worker_target=fake_worker, source_id="reconnect", min_open_failures=0)
    assert r["passed"], failed_checks(r)


def test_corrupt_input_is_rejected_or_failed_with_reason(suite):
    r = suite[1]["corrupt or unsupported video"]
    assert r["passed"], failed_checks(r)
    m = r["measurements"]
    assert (m["zero_length.mp4_http"], m["random_bytes.mp4_http"], m["truncated.mp4_http"]) == (400, 422, 422)
    assert TRUNCATED.match(m["truncated.avi_error"]) and m["intact.avi_job"] == "done"


def test_low_fps_reports_insufficient_data(suite):
    r = suite[1]["low FPS input"]
    assert r["passed"], failed_checks(r)
    m = r["measurements"]
    assert m["2fps_ready_candidates"] == 0 and set(m["2fps_forecast_states"]) == {"insufficient_data"}
    assert m["10fps_ready_candidates"] > 0 and m["live_dropped_stale_frames"] == 0


def test_queue_overflow_is_bounded(suite):
    r = suite[1]["queue overflow (fast source, slow processor)"]
    assert r["passed"], failed_checks(r)
    m = r["measurements"]
    assert m["dropped_capture_frames"] > 0 and m["max_latency_ms"] <= 750 and m["peak_traced_mb"] < 64


def test_service_is_unaffected_by_failures(suite):
    r = suite[1]["unaffected service during failures"]
    assert r["passed"], failed_checks(r)
    m = r["measurements"]
    assert m["second_job"] == "done" and m["health_non_200"] == m["job_list_non_200"] == 0


def test_carried_over_and_manual_items(suite):
    cache = suite[1]["partial or incompatible feature cache"]
    assert cache["passed"] is True and cache["evidence"]["test"].startswith("tests/test_aa_labels_features.py")
    manual = [r for r in suite[0]["records"] if r["kind"] == "manual"]
    assert {r["scenario"] for r in manual} == {"person crossing / ID switch", "physical webcam unplug (manual)",
                                               "network RTSP outage (manual)"}
    assert all(r["passed"] is None and r["instructions"] and not r.get("checks") for r in manual)


def test_generated_json_has_required_fields_and_computed_passed(suite):
    _, _, evidence_dir = suite
    records = json.loads((evidence_dir / "dip-63-controls.json").read_text())
    assert len(records) == 9
    for r in records:
        assert REQUIRED | {"kind", "injected_fault"} <= set(r) and EVIDENCE <= set(r["evidence"])
        if r["kind"] == "manual":
            assert r["passed"] is None and r["instructions"]
        else:
            assert "recovery" in r and r["checks"] and r["passed"] is all(c["passed"] for c in r["checks"])
    text = (evidence_dir / "dip-80-failure-recovery.md").read_text()
    assert "| Scenario | Injected fault | Result |" in text and text.count("NOT RUN") >= 3


def test_passed_is_computed_and_a_failing_check_is_reported(tmp_path):
    ok, bad = fc.check("a", "x", 1, True), fc.check("b", "y", 2, False)
    assert fc.record("s", "f", "e", [ok], {}, "r", "t", {})["passed"] is True
    failing = fc.record("s", "f", "e", [ok, bad], {"value": 2}, "r", "t", {})
    assert failing["passed"] is False and fc.record("s", "f", "e", [], {}, "r", "t", {})["passed"] is False
    run = {"run_id": "r", "git_commit": "c", "git_dirty": False, "command": "cmd", "duration_s": 0, "records": [failing]}
    fc.write_outputs(run, None, tmp_path)
    assert json.loads((tmp_path / "dip-63-controls.json").read_text())[0]["passed"] is False
    assert "| s | f | FAIL |" in (tmp_path / "dip-80-failure-recovery.md").read_text()


def test_aa_final_reads_the_generated_json(suite, pipeline):
    root, cfg = pipeline
    _, _, evidence_dir = suite
    (root / "controls.json").write_text((evidence_dir / "dip-63-controls.json").read_text())
    assert aa_final.main(["--config", str(cfg)]) == 0
    out, r = results(root)
    assert [c["scenario"] for c in r["controls"]][:2] == ["camera disconnect during live processing",
                                                          "corrupt or unsupported video"]
    report = (out / "report.md").read_text()
    assert "- PASS camera disconnect during live processing:" in report
    assert "- NOT RUN person crossing / ID switch:" in report and "- FAIL " not in report


def test_regenerating_keeps_recorded_manual_results(tmp_path):
    """Automated entries are replaced; filled manual entries survive; empty ones are recreated."""
    old_auto = {"scenario": "low FPS input", "expected": "old", "observed": "old run", "passed": False,
                "evidence": "old"}
    unplug = {"scenario": "physical webcam unplug (manual)", "expected": "e", "observed": "reconnected after 3 s",
              "passed": None, "evidence": "MacBook, 2026-12-20"}  # observed filled, verdict still open
    rtsp = {"scenario": "network RTSP outage (manual)", "expected": "e", "observed": "", "passed": False,
            "evidence": "lab"}  # an explicit verdict counts as recorded
    idswitch = {"scenario": "person crossing / ID switch", "expected": "e", "observed": "not run (manual)",
                "passed": None, "evidence": "x"}  # still empty -> recreated
    (tmp_path / "dip-63-controls.json").write_text(json.dumps([old_auto, unplug, rtsp, idswitch]))
    auto = fc.record("low FPS input", "f", "e", [fc.check("c", "x", 1, True)], {}, "r", "t", {})
    run = {"run_id": "r", "git_commit": "c", "git_dirty": False, "command": "cmd", "duration_s": 0,
           "records": [auto] + [{**item, "observed": fc.NOT_RUN, "passed": None, "evidence": {"test": "manual"}}
                                for item in fc.MANUAL]}
    fc.write_outputs(run, None, tmp_path)
    merged = {r["scenario"]: r for r in json.loads((tmp_path / "dip-63-controls.json").read_text())}
    assert list(merged) == [r["scenario"] for r in run["records"]]  # order and set come from the run
    assert merged["low FPS input"] == auto
    assert merged["physical webcam unplug (manual)"] == unplug and merged["network RTSP outage (manual)"] == rtsp
    recreated = merged["person crossing / ID switch"]
    assert recreated["passed"] is None and recreated["instructions"] and recreated["evidence"] == {"test": "manual"}
    report = (tmp_path / "dip-80-failure-recovery.md").read_text()
    assert "reconnected after 3 s" in report and "| network RTSP outage (manual) |  | FAIL |" in report
    # A missing file or missing entries simply produce fresh manual entries.
    (tmp_path / "dip-63-controls.json").unlink()
    fc.write_outputs(run, None, tmp_path)
    assert all(r["passed"] is None for r in json.loads((tmp_path / "dip-63-controls.json").read_text())
               if r["scenario"] != "low FPS input")
