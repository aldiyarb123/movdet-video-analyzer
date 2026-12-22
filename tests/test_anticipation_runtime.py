"""Real PyTorch forward passes; artifacts are explicitly test fixtures."""
from __future__ import annotations

import json
import time
from dataclasses import replace

import cv2
import numpy as np
import pytest

torch = pytest.importorskip("torch")

from anticipation_helpers import metadata
from test_interaction_features import scene, poses
from src.backend.app import create_app
from src.backend.config import Settings
from src.backend.schemas import JobStatus
from src.vision.anticipation import ForecastSession, _MODELS, load_gru
from src.vision.anticipation_artifact import ArtifactError
from src.vision.export_gru import export_artifact
from src.vision.gru_model import ActionGRU
from src.vision.interaction_features import FeatureConfig, InteractionFeatureExtractor
from src.vision.live_capture import CameraPipeline, CapturedFrame


@pytest.fixture
def artifact(tmp_path):
    _MODELS.clear()
    model = ActionGRU(hidden_size=8, num_layers=1)
    with torch.no_grad():
        for parameter in model.parameters(): parameter.zero_()
        model.head.bias.copy_(torch.tensor([-2.0, 3.0, -1.0]))
    manifest = export_artifact(model.state_dict(), metadata(), tmp_path / "fixture")
    settings = {"features": {"enabled": True, "history_s": 0.3},
                "anticipation": {"enabled": True, "model_id": "fixture"}}
    return tmp_path, settings, manifest


def loaded(artifact, device="cpu"):
    root, settings, _ = artifact
    return load_gru(root, settings["anticipation"]["model_id"], settings, [1.0], device, allow_test_fixture=True)


@pytest.fixture
def random_artifact(artifact):
    root, settings, _ = artifact
    with torch.random.fork_rng():
        torch.manual_seed(58)
        model = ActionGRU(hidden_size=8, num_layers=1)
    manifest = export_artifact(model.state_dict(), metadata(), root / "random")
    return root, {**settings, "anticipation": {**settings["anticipation"], "model_id": "random"}}, manifest


def warmed():
    extractor = InteractionFeatureExtractor(FeatureConfig(history_s=0.3))
    for t in (0, 0.1, 0.2): frame = extractor.update(scene(t), poses())
    return frame, extractor


def test_actual_tensor_model_loaded_once_and_shape_rejected(artifact, monkeypatch):
    calls, original = [], torch.load
    def count(*args, **kwargs):
        calls.append(kwargs)
        return original(*args, **kwargs)
    monkeypatch.setattr(torch, "load", count)
    first, second = loaded(artifact), loaded(artifact)
    assert first is second and len(calls) == 1 and calls[0]["weights_only"] is True
    frame, extractor = warmed()
    window = extractor.window(frame.candidates[0].key)
    a, timing = first.scores([window])
    b, _ = second.scores([window])
    assert np.array_equal(a, b) and a.shape == (1, 1, 3)
    assert timing["inference_ms"] >= timing["forward_ms"] >= 0
    with pytest.raises(ValueError): first.scores([replace(window, values=window.values[:-1])])


def test_warmup_no_event_and_visibility_are_distinct(artifact):
    engine = loaded(artifact)
    session = ForecastSession(engine, [1.0])
    extractor = InteractionFeatureExtractor(FeatureConfig(history_s=0.3))
    first = session.process(extractor.update(scene(0), poses()), extractor)
    assert {r["state"] for r in first["forecasts"]} == {"insufficient_data"}
    assert all(r["score"] is None and "warmup" in r["data_quality"] for r in first["forecasts"])
    for t in (0.1, 0.2): result = session.process(extractor.update(scene(t), poses()), extractor)
    assert all(r["state"] == "forecast" and r["action"] == "pickup" for r in result["forecasts"])
    assert all(r["artifact_purpose"] == "test_fixture" and "not_verified" in r["score_kind"] for r in result["forecasts"])
    bad = session.process(extractor.update(scene(0.3), ()), extractor)
    assert all(r["state"] == "insufficient_data" and "missing_pose" in r["data_quality"] for r in bad["forecasts"])
    with torch.no_grad(): engine.model.head.bias.copy_(torch.tensor([4.0, -2.0, -2.0]))
    frame, other = warmed()
    none = ForecastSession(engine, [1.0]).process(frame, other)
    assert all(r["state"] == "no_event" and r["action"] == "none" for r in none["forecasts"])


def test_handover_requires_a_second_current_participant(artifact):
    engine = loaded(artifact)
    with torch.no_grad(): engine.model.head.bias.copy_(torch.tensor([-2.0, -2.0, 4.0]))
    frame, extractor = warmed()
    result = ForecastSession(engine, [1.0]).process(frame, extractor)
    assert all(r["state"] == "forecast" and r["action"] == "handover" for r in result["forecasts"] if len(r["person_ids"]) == 2)
    assert all(r["state"] == "insufficient_data" and "missing_second_participant" in r["data_quality"] for r in result["forecasts"] if len(r["person_ids"]) == 1)


def test_same_prefix_has_same_scores_and_never_contains_future(random_artifact):
    engine = loaded(random_artifact)
    def run(later):
        session, extractor, records = ForecastSession(engine, [1.0]), InteractionFeatureExtractor(FeatureConfig(history_s=0.3)), []
        for t in (0, 0.1, 0.2, *later): records.append(session.process(extractor.update(scene(t), poses()), extractor))
        return records
    a, b = run((0.3, 0.4)), run((1.0, 2.0))
    for left, right in zip(a[:3], b[:3]):
        for x, y in zip(left["forecasts"], right["forecasts"]):
            assert {k:v for k,v in x.items() if k not in ("issued_at", "latency_ms")} == {k:v for k,v in y.items() if k not in ("issued_at", "latency_ms")}
    frame, extractor = warmed()
    original = extractor.window
    extractor.window = lambda key: replace(original(key), timestamps_s=(0.0, 0.1, 9.0))
    with pytest.raises(ValueError, match="noncausal"): ForecastSession(engine, [1]).process(frame, extractor)


def test_device_selection_never_silently_falls_back(random_artifact):
    if torch.backends.mps.is_available():
        frame, extractor = warmed()
        windows = [extractor.window(c.key) for c in frame.candidates]
        a, _ = loaded(random_artifact).scores(windows)
        b, _ = loaded(random_artifact, "mps").scores(windows)
        assert np.allclose(a, b, atol=1e-5) and loaded(random_artifact, "mps").device == "mps"
    if not torch.cuda.is_available():
        with pytest.raises(ArtifactError) as error: loaded(random_artifact, "cuda:0")
        assert error.value.code == "device_unavailable"


def test_bad_tensor_shapes_are_an_explicit_loading_error(artifact):
    root, _, manifest = artifact
    path = root / "fixture"
    torch.save({"head.bias": torch.zeros(99)}, path / "weights.pt")
    import hashlib
    data = manifest.model_dump()
    data["weights_sha256"] = hashlib.sha256((path / "weights.pt").read_bytes()).hexdigest()
    (path / "manifest.json").write_text(json.dumps(data))
    with pytest.raises(ArtifactError) as error: loaded(artifact)
    assert error.value.code == "incompatible_weights"


def test_low_score_lost_object_and_source_rewind_do_not_become_no_event(artifact):
    engine = loaded(artifact)
    engine.manifest.thresholds["pickup"] = [0.99999]
    frame, extractor = warmed()
    session = ForecastSession(engine, [1.0])
    result = session.process(frame, extractor)
    assert all(r["state"] == "below_threshold" and r["action"] == "pickup" for r in result["forecasts"])
    lost = extractor.update(scene(0.3, detections=scene().detections[:2]), poses())
    result = session.process(lost, extractor)
    assert result["forecasts"] and all(r["state"] == "insufficient_data" and "missing_detection" in r["data_quality"] for r in result["forecasts"])
    with pytest.raises(ValueError, match="prefix"): session.process(frame, extractor)
    with pytest.raises(ValueError, match="prefix"): session.process(replace(lost, source_id="other"), extractor)


def test_a_live_forecast_cannot_outlive_its_horizon_before_issue(artifact):
    frame, extractor = warmed()
    result = ForecastSession(loaded(artifact), [1]).process(
        frame, extractor, observed_monotonic=time.monotonic() - 2)
    assert all(r["state"] == "expired" and r["remaining_horizon_s"] == 0
               and "latency_exceeds_horizon" in r["data_quality"] for r in result["forecasts"])


def test_cancelled_forecast_file_has_no_complete_end_record(artifact, monkeypatch, tmp_path):
    from src.vision.pipeline import run_pipeline
    from src.vision.frame_processing import ProcessingCancelled
    engine = loaded(artifact)
    monkeypatch.setattr("src.vision.anticipation.load_gru", lambda *a, **k: engine)
    fake_vision(monkeypatch)
    path = tmp_path / "cancel.avi"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 10, (200, 100))
    for _ in range(6): writer.write(np.zeros((100, 200, 3), np.uint8))
    writer.release()
    stop = [False]
    def cancel(_): stop[0] = True
    settings = {**artifact[1], "classes": ["person", "backpack"]}
    with pytest.raises(ProcessingCancelled):
        run_pipeline(path, tmp_path / "out", settings, on_forecasts=cancel, should_stop=lambda:stop[0])
    rows = [json.loads(line) for line in (tmp_path / "out/forecasts.jsonl").read_text().splitlines()]
    assert rows[0]["record_type"] == "schema" and rows[-1]["record_type"] == "forecast_frame"


def fake_vision(monkeypatch):
    class Detector:
        def __init__(self, source_id, *args, **kwargs): self.source_id = source_id
        def process(self, image, *, frame_id, timestamp_s, timestamp_source):
            return replace(scene(timestamp_s, frame_id=frame_id), source_id=self.source_id, timestamp_source=timestamp_source)
    class Pose:
        def __init__(self, *args, **kwargs): pass
        def process(self, image): return poses()
    monkeypatch.setattr("src.vision.detector_tracker.YoloFrameProcessor", Detector)
    monkeypatch.setattr("src.vision.live_capture.YoloFrameProcessor", Detector)
    monkeypatch.setattr("src.vision.pose_features.YoloPoseEstimator", Pose)


def test_file_and_camera_use_identical_windows(random_artifact, monkeypatch, tmp_path):
    from src.vision.detector_tracker import track_video
    engine = loaded(random_artifact)
    monkeypatch.setattr("src.vision.anticipation.load_gru", lambda *a, **k: engine)
    fake_vision(monkeypatch)
    _, settings, _ = random_artifact
    image = np.zeros((100, 200, 3), np.uint8)
    path = tmp_path / "same.avi"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 10, (200, 100))
    for _ in range(6): writer.write(image)
    writer.release()
    offline = []
    track_video(path, classes=["person", "backpack"], source_id="same-session",
                feature_settings=settings["features"], anticipation_settings=settings["anticipation"], on_forecasts=offline.append)
    options = {"settings": {**settings, "backend": "yolo", "tracker": "bytetrack", "confidence": 0.35,
                             "classes": ["person", "backpack"]}, "device": "cpu"}
    camera = CameraPipeline("same-session", options)
    for i in range(6):
        result = camera.process(CapturedFrame(image, i, 1, i / 10, time.monotonic(), "2026-12-10T00:00:00Z", 1))
        assert [(r["action"],r["score"],r["state"],r["frame_id"]) for r in result["forecasts"]] == [(r["action"],r["score"],r["state"],r["frame_id"]) for r in offline[i]["forecasts"]]
        assert result["anticipation"]["latency_ms"]["capture_to_issue_ms"] >= 0


def test_full_file_job_exports_causal_forecasts_through_api(artifact, monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    import src.backend.app as app_module
    # Use settings allowed by the public API and enough frames to leave warmup.
    engine = loaded(artifact)
    config = FeatureConfig(history_s=1, sample_hz=2)
    export_artifact(engine.model.state_dict(), metadata(config), tmp_path / "api-fixture")
    engine = load_gru(tmp_path, "api-fixture", {"features": {"history_s": 1, "sample_hz": 2}},
                       [1.0], allow_test_fixture=True)
    monkeypatch.setattr("src.vision.anticipation.load_gru", lambda *a, **k: engine)
    monkeypatch.setattr(app_module, "preflight", lambda *a: None)  # production rejects test weights
    fake_vision(monkeypatch)
    path = tmp_path / "clip.avi"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 10, (200, 100))
    for _ in range(20): writer.write(np.zeros((100, 200, 3), np.uint8))
    writer.release()
    app = create_app(Settings(data_dir=tmp_path / "api", processor="pipeline"))
    with TestClient(app) as client:
        response = client.post("/api/jobs", files={"video": ("clip.avi",path.read_bytes(),"video/x-msvideo")}, data={"settings":json.dumps({"classes":["person","backpack"],"features":{"enabled":True,"history_s":1,"sample_hz":2},"anticipation":{"enabled":True}})})
        assert response.status_code == 201
        job = app.state.manager.wait(response.json()["id"])
        assert job.status == JobStatus.done, job.error
        result = client.get(f"/api/jobs/{job.id}/forecasts")
        assert result.status_code == 200 and result.headers["content-type"].startswith("application/x-ndjson")
        records = [json.loads(line) for line in result.text.splitlines()]
        assert records[0]["record_type"] == "schema" and records[-1]["complete"] is True
        assert [r["frame_id"] for r in records[1:-1]] == [0, 5, 10, 15]
        assert all(r["artifact_purpose"] == "test_fixture" for r in records[1:-1])
        assert any(f["state"] == "forecast" for r in records[1:-1] for f in r["forecasts"])


def test_tracks_json_records_resolved_model_id_version_and_sha(artifact, monkeypatch, tmp_path):
    """DIP-69: the job result names the exact artifact next to model_id."""
    from src.vision.pipeline import run_pipeline
    engine = loaded(artifact)
    monkeypatch.setattr("src.vision.anticipation.load_gru", lambda *a, **k: engine)
    fake_vision(monkeypatch)
    path = tmp_path / "model.avi"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 10, (200, 100))
    for _ in range(6): writer.write(np.zeros((100, 200, 3), np.uint8))
    writer.release()
    _, settings, manifest = artifact
    result = run_pipeline(path, tmp_path / "out", {**settings, "classes": ["person", "backpack"]})
    anticipation = json.loads(json.dumps(result))["anticipation"]  # as written to tracks.json
    assert anticipation["model_id"] == "fixture"
    assert anticipation["model_version"] == manifest.model_version
    assert anticipation["weights_sha256"] == manifest.weights_sha256
