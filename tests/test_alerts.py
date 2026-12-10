"""DIP-60: persistence, replay safety, history/review API and real H.264 evidence."""
from __future__ import annotations

import copy
import csv
import io
import json
import queue
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from src.backend.alert_models import AlertSettings, ConfirmationUpdate
from src.backend.alerts import AlertStore, ReviewConflict
from src.backend.app import create_app
from src.backend.config import Settings
from src.vision.alert_evidence import AlertSession


def forecast(t=3.0, *, source="recording-1", frame=None, **changes):
    frame = round(t * 10) if frame is None else frame
    return {"forecast_id": f"{source}/{frame}/{changes.get('action','pickup')}/{changes.get('horizon_s',1.0)}",
            "source_id": source, "frame_id": frame, "object_id": 3, "person_ids": [1],
            "object_class": "backpack", "observation_time_s": t, "timestamp_source": "fps",
            "issued_at": f"2026-12-10T06:00:{frame % 60:02}.000000+00:00", "horizon_s": 1.0,
            "horizon_end_time_s": t + changes.get("horizon_s", 1), "remaining_horizon_s": None,
            "state": "forecast", "action": "pickup", "score": 0.8, "threshold": 0.6,
            "score_kind": "softmax_score_not_verified_probability", "model_version": "diagnostic-v1",
            "weights_sha256": "a" * 64, "schema_version": "interaction-v1", "device": "cpu",
            "artifact_purpose": "test_fixture", "data_quality": [],
            "latency_ms": {"forward_ms": 1.0, "inference_ms": 2.0, "total_processing_ms": 3.0,
                           "capture_to_issue_ms": None}, **changes}


def add(store, record, policy=None, *, kind="file", run="job-1"):
    return store.ingest(record, policy or AlertSettings(enabled=True, save_clips=False), kind, run,
                        _allow_test_fixture=True)  # Private diagnostic injection; no HTTP equivalent.


def test_alert_selection_never_promotes_fixture_low_quality_or_expired_forecasts(tmp_path):
    store, p = AlertStore(tmp_path), AlertSettings(enabled=True)
    assert store.ingest(forecast(), p, "file", "job-1") is None
    for change in ({"state": "no_event", "action": "none"}, {"state": "insufficient_data"},
                   {"state": "expired"}, {"data_quality": ["missing_pose"]}, {"score": 0.5},
                   {"remaining_horizon_s": 0}, {"object_class": "car"}, {"action": "handover"}):
        assert add(store, forecast(**change), p) is None
    assert add(store, forecast(), AlertSettings(enabled=True, min_score=0.9)) is None
    assert store.page()["alerts"] == []


def test_grouping_preserves_first_issue_and_separates_versions_sources_and_horizons(tmp_path):
    store = AlertStore(tmp_path)
    first = forecast()
    initial = add(store, first)["alert"]
    repeat = add(store, forecast(4.0, score=0.95))["alert"]  # Inclusive agreed 1 s gap.
    assert repeat["id"] == initial["id"] and repeat["forecast_count"] == 2
    assert repeat["forecast"] == first and repeat["peak_score"] == 0.95
    assert repeat["confirmation"]["status"] == "unreviewed"
    assert add(AlertStore(tmp_path), forecast(4.0)) is None  # Replay after reopening the DB.
    assert add(store, forecast(3.5)) is None
    assert add(store, forecast(5.01))["alert"]["id"] != initial["id"]
    other = [add(store, forecast(6.0, **change))["alert"]["id"] for change in (
        {"model_version": "v2"}, {"weights_sha256": "b" * 64}, {"horizon_s": 2.0})]
    other.append(add(store, forecast(6.0), AlertSettings(enabled=True, min_score=0.7, save_clips=False))["alert"]["id"])
    other.append(add(store, forecast(6.0, source="camera/connection-2"), kind="camera", run="camera")["alert"]["id"])
    assert len(set(other)) == 5
    assert first == forecast()  # The caller's first forecast was never mutated.


def test_concurrent_replays_are_atomic(tmp_path):
    store = AlertStore(tmp_path)
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda _: add(store, forecast()), range(12)))
    assert sum(r is not None for r in results) == 1
    assert store.page()["alerts"][0]["forecast_count"] == 1


def test_history_keyset_has_no_duplicates_and_excludes_late_insertions(tmp_path):
    store = AlertStore(tmp_path)
    for i in range(4): add(store, forecast(3 + i * 2, source=f"source-{i}"))
    first = store.page(limit=2)
    late = add(store, forecast(20, source="late", issued_at="2026-12-10T05:00:00Z"))["alert"]
    second = store.page(limit=2, cursor=first["next_cursor"])
    ids = [r["id"] for r in first["alerts"] + second["alerts"]]
    assert len(set(ids)) == 4 and late["id"] not in ids and second["next_cursor"] is None
    with pytest.raises(ValueError, match="cursor"):
        store.page({"action": "handover"}, cursor=first["next_cursor"])


def test_confirmation_is_separate_versioned_and_survives_restart(tmp_path):
    store = AlertStore(tmp_path)
    original = add(store, forecast())["alert"]
    change = ConfirmationUpdate(status="confirmed", expected_revision=0, reviewer="team-reviewer", note="Checked clip")
    updated = store.confirm(original["id"], change)
    assert updated["forecast"] == original["forecast"] and updated["confirmation"]["revision"] == 1
    assert len(updated["review_history"]) == 1
    with pytest.raises(ReviewConflict): store.confirm(original["id"], change)
    later = add(store, forecast(3.5))["alert"]
    assert later["confirmation"] == updated["confirmation"]
    assert AlertStore(tmp_path).get(original["id"])["confirmation"]["status"] == "confirmed"


def test_api_filters_exports_review_errors_and_pending_recovery(tmp_path):
    app = create_app(Settings(data_dir=tmp_path))
    store = app.state.alerts
    with TestClient(app) as client:
        a = add(store, forecast())["alert"]
        b = add(store, forecast(8.0, action="handover", person_ids=[1, 2]),
                AlertSettings(enabled=True))["alert"]
        assert client.get("/api/alerts", params={"action": "handover"}).json()["alerts"][0]["id"] == b["id"]
        assert client.get("/api/alerts", params={"min_score": 0.9}).json()["alerts"] == []
        assert client.get("/api/alerts/not-found").status_code == 404
        assert client.get("/api/alerts", params={"since": "2026-12-10"}).status_code == 422
        assert client.get("/api/alerts", params={"cursor": "broken"}).status_code == 422
        assert client.get(f"/api/alerts/{b['id']}/clip").status_code == 202
        assert client.get(f"/api/alerts/{a['id']}/clip").status_code == 409
        payload = {"status": "rejected", "reviewer": "reviewer", "note": '=HYPERLINK("bad")', "expected_revision": 0}
        assert client.patch(f"/api/alerts/{a['id']}/confirmation", json=payload).status_code == 200
        assert client.patch(f"/api/alerts/{a['id']}/confirmation", json=payload).status_code == 409
        exported = client.get("/api/alerts/export.json", params={"confirmation": "rejected"}).json()
        assert [r["id"] for r in exported["alerts"]] == [a["id"]]
        rows = list(csv.DictReader(io.StringIO(client.get("/api/alerts/export.csv").text)))
        assert next(r for r in rows if r["id"] == a["id"])["note"].startswith("'=")
        store.update_clip(a["id"], state="ready", url=f"/api/alerts/{a['id']}/clip")
        assert client.get(f"/api/alerts/{a['id']}/clip").status_code == 404
        assert store.get(a["id"])["clip"]["state"] == "missing"
    restarted = create_app(Settings(data_dir=tmp_path))
    with TestClient(restarted) as client:
        assert client.get(f"/api/alerts/{b['id']}").json()["clip"]["state"] == "interrupted"
        assert client.get(f"/api/alerts/{a['id']}").json()["confirmation"]["status"] == "rejected"


def test_storage_failure_is_503_without_paths_and_health_still_works(tmp_path):
    app = create_app(Settings(data_dir=tmp_path))
    (tmp_path / "alerts").write_text("storage path is blocked by a regular file")
    with TestClient(app) as client:
        response = client.get("/api/alerts")
        assert response.status_code == 503 and response.json()["detail"]["code"] == "alert_storage_unavailable"
        assert str(tmp_path) not in response.text
        assert client.get("/api/health").status_code == 200


def test_real_h264_pre_post_roll_is_downstream_and_forecast_stays_unchanged(tmp_path):
    store = AlertStore(tmp_path)
    p = AlertSettings(enabled=True, pre_roll_s=1, post_roll_s=1)
    record = forecast(2)
    original = copy.deepcopy(record)
    with AlertSession(store, p, "file", "job-1", "recording-1", _allow_test_fixture=True) as session:
        for i in range(41):
            image = np.full((48, 64, 3), i * 4, np.uint8)
            session.feed(i, i / 10, [record] if i == 20 else [], image=image)
    alert = store.page()["alerts"][0]
    assert record == original and alert["forecast"] == original
    clip = alert["clip"]
    assert clip["state"] == "ready" and clip["start_s"] == 1 and clip["end_s"] == 3
    assert clip["pre_roll_complete"] and clip["post_roll_complete"] and clip["codec"] == "h264"
    cap = cv2.VideoCapture(str(store.clip_path(alert["id"])))
    ok, first = cap.read()
    assert ok and abs(float(first.mean()) - 40) < 10 and int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) == 21
    cap.release()


def test_partial_roll_encoder_failure_and_source_identity_are_explicit(tmp_path):
    store = AlertStore(tmp_path)
    def broken(*args): raise RuntimeError("encoder unavailable")
    p = AlertSettings(enabled=True, pre_roll_s=1, post_roll_s=1)
    with AlertSession(store, p, "camera", "cam", "recording-1", encoder=broken, _allow_test_fixture=True) as session:
        session.feed(0, 0.0, [forecast(0)], image=np.zeros((48, 64, 3), np.uint8))
        with pytest.raises(ValueError, match="identity"):
            session.feed(1, 0.1, [forecast(0.1, source="other")], image=np.zeros((48, 64, 3), np.uint8))
    assert store.page()["alerts"][0]["clip"]["state"] == "failed"
    assert store.page()["alerts"][0]["clip"]["error_code"] == "clip_encoding_failed"


def test_camera_worker_persists_even_without_a_websocket_consumer(tmp_path, monkeypatch):
    from src.backend.camera_models import CameraSource, CameraStart
    from src.backend.cameras import camera_worker
    from src.backend.schemas import AnalysisSettings
    def diagnostic(cls, root, settings, kind, run, source):
        return cls(AlertStore(root), settings["alerts"], kind, run, source, _allow_test_fixture=True)
    monkeypatch.setattr(AlertSession, "from_settings", classmethod(diagnostic))
    stop = threading.Event()
    class Capture:
        def isOpened(self): return True
        def read(self):
            time.sleep(0.01)
            return True, np.full((48, 64, 3), 80, np.uint8)
        def release(self): pass
    class Pipeline:
        def __init__(self, source, options): self.source, self.count = source, 0
        def process(self, frame):
            self.count += 1
            records = [forecast(frame.timestamp_s, source=self.source, frame=frame.frame_id,
                                timestamp_source="capture_monotonic", remaining_horizon_s=1.0)] if self.count == 10 else []
            if self.count >= 45: stop.set()
            return {"source_id": self.source, "forecasts": records}
    settings = AnalysisSettings(classes=["person", "backpack"], features={"enabled": True},
                                anticipation={"enabled": True}, alerts={"enabled": True, "pre_roll_s": 0.05, "post_roll_s": 0.15})
    options = CameraStart(source_id="fake", settings=settings).model_dump()
    options["_alerts_root"] = str(tmp_path)
    packets, events = queue.Queue(maxsize=1), queue.Queue(maxsize=16)
    camera_worker("camera-1", CameraSource("fake", "webcam"), options, stop, packets, events,
                  capture_factory=lambda *_: Capture(), pipeline_factory=Pipeline, silence_native=False)
    alerts = AlertStore(tmp_path).page()["alerts"]
    assert len(alerts) == 1 and alerts[0]["source_kind"] == "camera" and alerts[0]["run_id"] == "camera-1"
    assert alerts[0]["source_id"] == "camera-1/connection-1"
    assert alerts[0]["clip"]["state"] in {"ready", "partial"} and packets.qsize() == 1


def test_clip_capacity_fails_explicitly_and_reconnect_cannot_mix_buffers(tmp_path, monkeypatch):
    monkeypatch.setattr("src.vision.alert_evidence.MAX_PENDING", 1)
    store, p = AlertStore(tmp_path), AlertSettings(enabled=True, pre_roll_s=1, post_roll_s=1)
    records = [forecast(0, object_id=i, forecast_id=f"candidate-{i}") for i in (3, 4)]
    with AlertSession(store, p, "camera", "cam", "recording-1", _allow_test_fixture=True) as session:
        session.feed(0, 0, records, image=np.zeros((48, 64, 3), np.uint8))
        assert len(session.pending) == 1
    alerts = store.page()["alerts"]
    assert len(alerts) == 2
    assert {a["clip"]["state"] for a in alerts} == {"partial", "failed"}
    assert any(a["clip"]["error_code"] == "clip_candidate_capacity" for a in alerts)
    with AlertSession(store, p, "camera", "cam", "connection-2", _allow_test_fixture=True) as second:
        second.feed(0, 0, [forecast(0, source="connection-2")], image=np.ones((48, 64, 3), np.uint8))
        assert len(second.ring) == 1
    assert len(store.page()["alerts"]) == 3


def test_actual_file_job_records_diagnostic_gru_alerts_and_clip_through_http(tmp_path, monkeypatch):
    torch = pytest.importorskip("torch")
    from anticipation_helpers import metadata
    from test_anticipation_runtime import fake_vision
    from src.vision.anticipation import load_gru
    from src.vision.export_gru import export_artifact
    from src.vision.gru_model import ActionGRU
    from src.vision.interaction_features import FeatureConfig
    import src.backend.app as app_module

    model = ActionGRU(hidden_size=8, num_layers=1)
    with torch.no_grad():
        for parameter in model.parameters(): parameter.zero_()
        model.head.bias.copy_(torch.tensor([-2.0, 3.0, -1.0]))
    config = FeatureConfig(history_s=1, sample_hz=2)
    export_artifact(model.state_dict(), metadata(config), tmp_path / "fixture")
    engine = load_gru(tmp_path, "fixture", {"features": config.to_dict()}, [1.0], allow_test_fixture=True)
    monkeypatch.setattr("src.vision.anticipation.load_gru", lambda *a, **k: engine)
    monkeypatch.setattr(app_module, "preflight", lambda *_: None)
    def diagnostic(cls, root, settings, kind, run, source):
        return cls(AlertStore(root), settings["alerts"], kind, run, source, _allow_test_fixture=True)
    monkeypatch.setattr(AlertSession, "from_settings", classmethod(diagnostic))
    fake_vision(monkeypatch)
    path = tmp_path / "input.avi"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 10, (200, 100))
    for i in range(40): writer.write(np.full((100, 200, 3), i * 4, np.uint8))
    writer.release()
    settings = {"classes": ["person", "backpack"], "features": {"enabled": True, "history_s": 1, "sample_hz": 2},
                "anticipation": {"enabled": True, "model_id": "fixture"},
                "alerts": {"enabled": True, "pre_roll_s": 0.5, "post_roll_s": 0.5}}
    app = create_app(Settings(data_dir=tmp_path / "api", processor="pipeline"))
    with TestClient(app) as client:
        response = client.post("/api/jobs", files={"video": ("input.avi", path.read_bytes(), "video/x-msvideo")},
                               data={"settings": json.dumps(settings)})
        assert response.status_code == 201, response.text
        job_id = response.json()["id"]
        job = app.state.manager.wait(job_id)
        assert job.status == "done", job.error
        alerts = client.get("/api/alerts", params={"run_id": job_id}).json()["alerts"]
        assert alerts and all(a["source_id"] == job_id and a["forecast"]["artifact_purpose"] == "test_fixture" for a in alerts)
        assert all(a["forecast_count"] > 1 and a["confirmation"]["status"] == "unreviewed" for a in alerts)
        for alert in alerts:
            media = client.get(alert["clip"]["url"])
            assert media.status_code == 200 and "video/mp4" in media.headers["content-type"]
            assert len(media.content) > 100 and alert["clip"]["state"] == "partial"
            ranged = client.get(alert["clip"]["url"], headers={"Range": "bytes=0-63"})
            assert ranged.status_code == 206 and ranged.content == media.content[:64]
        # Alerts/evidence remain independent of the finite job's retention.
        assert client.delete(f"/api/jobs/{job_id}").status_code == 204
        assert client.get(f"/api/alerts/{alerts[0]['id']}").status_code == 200
        assert client.get(alerts[0]["clip"]["url"]).status_code == 200
