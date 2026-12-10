from __future__ import annotations

import json
from dataclasses import replace

import numpy as np
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from anticipation_helpers import metadata, write_manifest
from src.backend.app import create_app
from src.backend.config import Settings
from src.backend.schemas import AnalysisSettings
from src.vision.anticipation_artifact import ArtifactError, ArtifactManifest, encode_windows, read_artifact, validate_runtime
from src.vision.interaction_features import FEATURE_NAMES, CandidateKey, FeatureWindow


@pytest.mark.parametrize("mutation", ["schema", "order", "std_zero", "std_nan", "horizon", "labels", "temperature", "extra"])
def test_manifest_rejects_incompatible_training_contract(mutation):
    data = metadata()
    data["weights_sha256"] = "0" * 64
    if mutation == "schema": data["schema_version"] = "future-v2"
    if mutation == "order": data["feature_names"] = list(reversed(data["feature_names"]))
    if mutation == "std_zero": data["normalization"]["std"][0] = 0
    if mutation == "std_nan": data["normalization"]["std"][0] = float("nan")
    if mutation == "horizon": data["horizons_s"] = [3.0]
    if mutation == "labels": data["labels"] = ["none", "pickup", "pickup"]
    if mutation == "temperature": data["temperature"] = []
    if mutation == "extra": data["architecture"]["bidirectional"] = True
    with pytest.raises(ValidationError): ArtifactManifest.model_validate(data)


def test_missing_hash_mismatch_and_untrained_weights_are_explicit(tmp_path):
    with pytest.raises(ArtifactError, match="DIP-57") as error: read_artifact(tmp_path, "absent")
    assert error.value.code == "model_not_found"
    path = tmp_path / "fixture"
    write_manifest(path, metadata())
    with pytest.raises(ArtifactError) as error: read_artifact(tmp_path, "fixture")
    assert error.value.code == "untrained_artifact"
    read_artifact(tmp_path, "fixture", allow_test_fixture=True)
    (path / "weights.pt").write_bytes(b"changed")
    with pytest.raises(ArtifactError) as error: read_artifact(tmp_path, "fixture", allow_test_fixture=True)
    assert error.value.code == "weights_hash_mismatch"


@pytest.mark.parametrize("model_id", ["../outside", "/tmp/weights", "rtsp://secret@host", "..", "a/b"])
def test_model_ids_cannot_address_arbitrary_paths(tmp_path, model_id):
    with pytest.raises(ArtifactError) as error: read_artifact(tmp_path, model_id)
    assert "secret" not in str(error.value)


def test_runtime_rejects_different_extractor_or_horizon():
    manifest = ArtifactManifest.model_validate({**metadata(), "weights_sha256": "0" * 64})
    settings = {"features": {"history_s": 0.3}}
    validate_runtime(manifest, settings, [1.0])
    with pytest.raises(ArtifactError) as error: validate_runtime(manifest, settings, [2.0])
    assert error.value.code == "unsupported_horizon"
    with pytest.raises(ArtifactError) as error: validate_runtime(manifest, {"features": {}}, [1.0])
    assert error.value.code == "incompatible_extractor"


def test_missing_values_are_zero_after_normalization_and_masks_are_inputs():
    manifest = ArtifactManifest.model_validate({**metadata(), "weights_sha256": "0" * 64})
    norm = manifest.normalization.model_copy(update={"mean": [2.0] * 149, "std": [2.0] * 149})
    window = FeatureWindow(CandidateKey(10, (1,)), ((0.0,) * 149, (4.0,) * 149),
                           ((False,) * 149, (True,) * 149), (None, 0.1), (None, 1), False)
    encoded = encode_windows([window], norm)
    assert encoded.shape == (1, 2, len(FEATURE_NAMES) * 2)
    assert np.all(encoded[0, 0] == 0) and np.all(encoded[0, 1] == 1)
    with pytest.raises(ValueError): encode_windows([replace(window, values=((float("inf"),) * 149,) * 2)], norm)


@pytest.mark.parametrize("options", [{"enabled": True}, {"enabled": True, "model_id": "../outside"},
    {"enabled": False, "horizons_s": [1, 1]}, {"enabled": False, "horizons_s": [3]},
    {"enabled": False, "allow_test_fixture": True}])
def test_invalid_public_prediction_settings(options):
    with pytest.raises(ValidationError): AnalysisSettings(anticipation=options)


def test_api_missing_model_503_and_untrained_artifact_is_not_exposed_as_ready(tmp_path):
    root = tmp_path / "models"
    write_manifest(root / "fixture", metadata())
    app = create_app(Settings(data_dir=tmp_path / "data", processor="pipeline", anticipation_models_root=root))
    settings = {"classes": ["person", "backpack"], "features": {"enabled": True},
                "anticipation": {"enabled": True, "model_id": "absent"}}
    with TestClient(app) as client:
        listing = client.get("/api/anticipation/models")
        assert listing.json()["state"] == "model_unavailable"
        assert listing.json()["models"][0]["error_code"] == "untrained_artifact"
        response = client.post("/api/jobs", files={"video": ("test.mp4", b"placeholder", "video/mp4")}, data={"settings": json.dumps(settings)})
        assert response.status_code == 503 and response.json()["detail"]["code"] == "model_not_found"
        assert client.get("/api/jobs").json()["jobs"] == []
        response = client.post("/api/cameras", json={"source_id": "webcam-0", "settings": settings})
        assert response.status_code == 503 and response.json()["detail"]["code"] == "model_not_found"
        assert client.get("/api/cameras").json()["cameras"] == []
