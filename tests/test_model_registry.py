"""DIP-69: model upload, compatibility validation, activation, active lookup and rollback.

Synthetic artifacts only (hash-valid bytes, no real weights); PyTorch is not required.
"""
from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import src.backend.app as app_module
import src.backend.model_registry as registry
from src.backend.app import create_app
from src.backend.config import Settings
from src.vision.interaction_features import FEATURE_NAMES, FeatureConfig

from anticipation_helpers import metadata, write_manifest

CONFIG = FeatureConfig(history_s=1, sample_hz=2)


def trained(version="v1", **changes):
    """A manifest that passes every check: purpose=trained with synthetic provenance."""
    return {**metadata(CONFIG), "purpose": "trained", "model_version": version, **changes}


def files(data, weights=None, sha=None):
    weights = weights if weights is not None else f"synthetic-{data['model_version']}".encode()
    manifest = {**data, "weights_sha256": sha or hashlib.sha256(weights).hexdigest()}
    return {"manifest": ("manifest.json", json.dumps(manifest).encode(), "application/json"),
            "weights": ("weights.pt", weights, "application/octet-stream")}


@pytest.fixture
def env(tmp_path):
    root = tmp_path / "models"
    app = create_app(Settings(data_dir=tmp_path / "data", processor="pipeline", anticipation_models_root=root,
                              camera_sources_path=tmp_path / "cameras.local.json"))
    with TestClient(app) as client:
        yield client, root


def upload(client, model_id, data, **kwargs):
    return client.post("/api/anticipation/models", data={"model_id": model_id}, files=files(data, **kwargs))


def installed(root):
    return sorted(p.name for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")) if root.exists() else []


def active(client):
    return client.get("/api/anticipation/models/active").json()


def test_compatible_artifact_upload_is_not_active_until_activated(env):
    client, root = env
    assert active(client) == {"active": None, "state": "model_unavailable"}
    response = upload(client, "model-a", trained("a-1"))
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["model_id"] == "model-a" and body["model_version"] == "a-1" and body["active"] is False
    assert body["labels"] == ["none", "pickup", "handover"]
    assert str(root) not in response.text  # never expose file system paths
    assert active(client)["active"] is None
    assert installed(root) == ["model-a"]  # staging directory removed

    response = client.post("/api/anticipation/models/model-a/activate")
    assert response.status_code == 200, response.text
    current = active(client)
    assert current["active"] == "model-a" and current["model_version"] == "a-1" and current["state"] == "available"
    assert current["weights_sha256"] == body["weights_sha256"] and current["activated_at"]
    listing = client.get("/api/anticipation/models").json()
    assert listing["active_model_id"] == "model-a" and listing["models"][0]["active"] is True


@pytest.mark.parametrize("names", [list(reversed(FEATURE_NAMES)), list(FEATURE_NAMES)[:-1]],
                         ids=["changed_order", "missing_feature"])
def test_incompatible_feature_contract_is_rejected_and_active_model_kept(env, names):
    client, root = env
    upload(client, "model-a", trained("a-1"))
    client.post("/api/anticipation/models/model-a/activate")
    response = upload(client, "model-c", trained("c-1", feature_names=names))
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "incompatible_feature_contract"
    assert installed(root) == ["model-a"] and not (root / "model-c").exists()
    assert active(client)["active"] == "model-a"


def test_wrong_schema_version_is_an_incompatible_feature_contract(env):
    client, root = env
    response = upload(client, "model-c", trained("c-1", schema_version="interaction-v0"))
    assert response.json()["detail"]["code"] == "incompatible_feature_contract"
    assert installed(root) == []


def test_incompatible_class_order_is_rejected_and_active_model_kept(env):
    client, root = env
    upload(client, "model-a", trained("a-1"))
    client.post("/api/anticipation/models/model-a/activate")
    response = upload(client, "model-c", trained("c-1", labels=["none", "handover", "pickup"]))
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "incompatible_class_order"
    assert installed(root) == ["model-a"] and active(client)["active"] == "model-a"


def test_unsupported_horizon_is_rejected(env):
    client, root = env
    data = trained("c-1", horizons_s=[3.0], temperature=[1.0])
    response = upload(client, "model-c", data)
    assert response.json()["detail"]["code"] == "incompatible_horizons" and installed(root) == []


@pytest.mark.parametrize("change,code", [({"purpose": "test_fixture"}, "untrained_artifact"),
                                         ({"tracker": "unknown"}, "invalid_manifest")])
def test_existing_read_artifact_checks_are_applied(env, change, code):
    client, root = env
    response = upload(client, "model-c", trained("c-1", **change))
    assert response.status_code == 422 and response.json()["detail"]["code"] == code
    assert installed(root) == []


def test_weights_not_matching_manifest_sha256_install_nothing(env):
    client, root = env
    response = upload(client, "model-c", trained("c-1"), sha="0" * 64)
    assert response.status_code == 422 and response.json()["detail"]["code"] == "weights_hash_mismatch"
    assert installed(root) == []
    assert not any(p.name.startswith(".upload-") for p in root.iterdir())


def test_oversized_weights_are_rejected_before_install(env, monkeypatch):
    client, root = env
    monkeypatch.setattr(registry, "MAX_WEIGHTS_BYTES", 8)
    response = upload(client, "model-c", trained("c-1"), weights=b"x" * 9)
    assert response.status_code == 413 and response.json()["detail"]["code"] == "artifact_too_large"
    assert installed(root) == []


def test_duplicate_model_id_is_409_and_keeps_the_original(env):
    client, root = env
    first = upload(client, "model-a", trained("a-1")).json()
    response = upload(client, "model-a", trained("a-2"))
    assert response.status_code == 409 and response.json()["detail"]["code"] == "model_exists"
    manifest = json.loads((root / "model-a" / "manifest.json").read_text())
    assert manifest["model_version"] == "a-1" and manifest["weights_sha256"] == first["weights_sha256"]


@pytest.mark.parametrize("model_id", ["../outside", ".hidden", "a b"])
def test_upload_rejects_model_ids_that_are_not_plain_names(env, model_id):
    client, root = env
    response = upload(client, model_id, trained("a-1"))
    assert response.status_code == 422 and installed(root) == []


def test_rollback_demo_returns_to_previous_version(env):
    client, root = env
    response = client.post("/api/anticipation/models/rollback")
    assert response.status_code == 409 and response.json()["detail"]["code"] == "no_previous_model"
    upload(client, "model-a", trained("a-1"))
    upload(client, "model-b", trained("b-1"))
    client.post("/api/anticipation/models/model-a/activate")
    assert client.post("/api/anticipation/models/rollback").status_code == 409  # only one version so far
    client.post("/api/anticipation/models/model-b/activate")
    assert active(client)["active"] == "model-b"

    response = client.post("/api/anticipation/models/rollback")
    assert response.status_code == 200, response.text
    assert response.json()["model_id"] == "model-a" and response.json()["action"] == "rollback"
    assert active(client)["active"] == "model-a" and active(client)["model_version"] == "a-1"
    history = client.get("/api/anticipation/models/history").json()["history"]
    assert [(e["model_id"], e["action"]) for e in history] == [
        ("model-a", "activate"), ("model-b", "activate"), ("model-a", "rollback")]
    assert json.loads((root / "registry.json").read_text())["active"] == "model-a"


def test_activation_of_missing_model_is_404(env):
    client, _ = env
    response = client.post("/api/anticipation/models/absent/activate")
    assert response.status_code == 404 and response.json()["detail"]["code"] == "model_not_found"


def test_activation_of_artifact_that_became_invalid_keeps_active_model(env):
    client, root = env
    upload(client, "model-a", trained("a-1"))
    upload(client, "model-b", trained("b-1"))
    client.post("/api/anticipation/models/model-a/activate")
    (root / "model-b" / "weights.pt").write_bytes(b"changed after upload")
    response = client.post("/api/anticipation/models/model-b/activate")
    assert response.status_code == 422 and response.json()["detail"]["code"] == "weights_hash_mismatch"
    assert active(client)["active"] == "model-a"
    assert len(client.get("/api/anticipation/models/history").json()["history"]) == 1


def test_rollback_target_that_became_invalid_keeps_active_model(env):
    client, root = env
    for name in ("model-a", "model-b"):
        upload(client, name, trained(f"{name}-1"))
        client.post(f"/api/anticipation/models/{name}/activate")
    (root / "model-a" / "weights.pt").write_bytes(b"tampered")
    response = client.post("/api/anticipation/models/rollback")
    assert response.status_code == 422 and active(client)["active"] == "model-b"


def test_artifact_replaced_by_hand_is_not_a_valid_rollback_target(env):
    client, root = env
    for name in ("model-a", "model-b"):
        upload(client, name, trained(f"{name}-1"))
        client.post(f"/api/anticipation/models/{name}/activate")
    (root / "model-a").rename(root / "old-a")
    write_manifest(root / "model-a", trained("a-other"), weights=b"other weights")
    response = client.post("/api/anticipation/models/rollback")
    assert response.status_code == 422 and response.json()["detail"]["code"] == "artifact_changed"
    assert active(client)["active"] == "model-b"


def test_failed_registry_write_leaves_previous_file_intact(env, monkeypatch):
    client, root = env
    upload(client, "model-a", trained("a-1"))
    upload(client, "model-b", trained("b-1"))
    client.post("/api/anticipation/models/model-a/activate")
    before = (root / "registry.json").read_bytes()

    def broken_dump(obj, handle, **kwargs):
        handle.write('{"active": "model-b", "hist')  # partial content, then a crash
        raise OSError("disk full")

    monkeypatch.setattr(registry.json, "dump", broken_dump)
    with pytest.raises(OSError):
        registry.activate(root, "model-b")
    monkeypatch.undo()
    assert (root / "registry.json").read_bytes() == before
    assert not list(root.glob(".registry-*.tmp"))
    assert active(client)["active"] == "model-a"


def test_unreadable_registry_is_reported_not_guessed(env):
    client, root = env
    root.mkdir(parents=True, exist_ok=True)
    (root / "registry.json").write_text("{broken")
    response = client.get("/api/anticipation/models/active")
    assert response.status_code == 503 and response.json()["detail"]["code"] == "registry_unavailable"


def test_concurrent_activations_keep_a_valid_registry(tmp_path):
    root = tmp_path / "models"
    for name in ("model-a", "model-b"):
        write_manifest(root / name, trained(f"{name}-1"), weights=name.encode())
    threads = [threading.Thread(target=registry.activate, args=(root, ("model-a", "model-b")[i % 2]))
               for i in range(16)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    state = json.loads((root / "registry.json").read_text())
    assert len(state["history"]) == 16 and state["active"] == state["history"][-1]["model_id"]


def test_missing_registry_keeps_the_previous_default(tmp_path):
    assert registry.resolve_model_id(tmp_path / "models") == "action-gru-v1"
    assert registry.resolve_model_id(tmp_path / "models", "explicit") == "explicit"


def test_job_without_model_id_records_active_model_and_ignores_later_activation(env, monkeypatch):
    client, root = env
    monkeypatch.setattr("src.vision.anticipation.torch_device", lambda device: None)  # no torch needed
    monkeypatch.setattr(app_module, "video_metadata", lambda path: {})
    seen = []

    def processor(video, out_dir, settings, progress, should_stop):
        seen.append(settings["anticipation"]["model_id"])
        return {"frames": 0, "fps": 1.0, "tracks": []}

    client.app.state.manager.processor = processor
    upload(client, "model-a", trained("a-1"))
    upload(client, "model-b", trained("b-1"))
    client.post("/api/anticipation/models/model-a/activate")
    settings = {"classes": ["person", "backpack"],
                "features": {"enabled": True, "history_s": 1, "sample_hz": 2},
                "anticipation": {"enabled": True}}
    response = client.post("/api/jobs", files={"video": ("clip.mp4", b"placeholder", "video/mp4")},
                           data={"settings": json.dumps(settings)})
    assert response.status_code == 201, response.text
    job = response.json()
    assert job["settings"]["anticipation"]["model_id"] == "model-a"
    assert job["anticipation_model"]["model_id"] == "model-a"
    assert job["anticipation_model"]["model_version"] == "a-1"

    client.post("/api/anticipation/models/model-b/activate")  # later activation
    client.app.state.manager.wait(job["id"])
    stored = client.get(f"/api/jobs/{job['id']}").json()
    assert stored["anticipation_model"]["model_id"] == "model-a" and seen == ["model-a"]

    # Explicit model_id keeps working as before.
    explicit = {**settings, "anticipation": {"enabled": True, "model_id": "model-a"}}
    response = client.post("/api/jobs", files={"video": ("clip.mp4", b"placeholder", "video/mp4")},
                           data={"settings": json.dumps(explicit)})
    assert response.json()["anticipation_model"]["model_id"] == "model-a"


def test_camera_session_without_model_id_records_active_model(tmp_path, monkeypatch):
    from src.backend.camera_models import CameraSource, CameraStart
    from src.backend.cameras import CameraManager
    from test_cameras import crash_worker

    root = tmp_path / "models"
    write_manifest(root / "model-a", trained("a-1"), weights=b"a")
    write_manifest(root / "model-b", trained("b-1"), weights=b"b")
    registry.activate(root, "model-a")
    monkeypatch.setattr("src.vision.anticipation.torch_device", lambda device: None)
    manager = CameraManager({"fake": CameraSource("fake", "webcam")}, worker_target=crash_worker, model_root=root)
    try:
        settings = {"classes": ["person", "backpack"], "features": {"enabled": True, "history_s": 1, "sample_hz": 2},
                    "anticipation": {"enabled": True}}
        session = manager.start(CameraStart(source_id="fake", settings=settings))
        registry.activate(root, "model-b")  # does not affect the started session
        snapshot = manager.get(session.id).snapshot()
        assert snapshot.settings.settings.anticipation.model_id == "model-a"
        assert snapshot.anticipation_model.model_id == "model-a"
        assert snapshot.anticipation_model.model_version == "a-1"
    finally:
        manager.shutdown()


def test_history_endpoint_lists_activations_in_order_without_paths(env):
    client, root = env
    assert client.get("/api/anticipation/models/history").json() == {"history": []}
    upload(client, "model-a", trained("a-1"))
    client.post("/api/anticipation/models/model-a/activate")
    response = client.get("/api/anticipation/models/history")
    assert response.status_code == 200 and str(root) not in response.text
    (entry,) = response.json()["history"]
    assert set(entry) == {"model_id", "model_version", "weights_sha256", "activated_at", "action"}
    assert entry["model_id"] == "model-a" and entry["model_version"] == "a-1" and entry["action"] == "activate"
