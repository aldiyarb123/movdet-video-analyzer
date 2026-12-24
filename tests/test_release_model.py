from pathlib import Path

import pytest

torch = pytest.importorskip("torch")

from anticipation_helpers import metadata
from src.backend.model_registry import active_model_id, history
from src.backend.release_model import activate_release
from src.vision.anticipation_artifact import ArtifactError
from src.vision.export_gru import export_artifact
from src.vision.gru_model import ActionGRU
from src.vision.interaction_features import FeatureConfig


def artifact(folder: Path, version, purpose="trained"):
    manifest = dict(metadata(FeatureConfig(history_s=1, sample_hz=2)),
                    model_version=version, purpose=purpose)
    architecture = manifest["architecture"]
    model = ActionGRU(architecture["hidden_size"], architecture["num_layers"],
                      len(manifest["horizons_s"]), len(manifest["labels"]), architecture.get("dropout", 0.0))
    export_artifact(model.state_dict(), manifest, folder)
    return folder


def test_bootstrap_is_idempotent_and_preserves_active_model_on_conflict(tmp_path):
    root = tmp_path / "models"
    source = artifact(tmp_path / "first", "v1")
    activate_release(root, source, "pd2")
    activate_release(root, source, "pd2")
    assert active_model_id(root) == "pd2"
    assert len(history(root)) == 1
    with pytest.raises(ArtifactError, match="belongs to another artifact"):
        activate_release(root, artifact(tmp_path / "other", "v2"), "pd2")
    assert len(history(root)) == 1


def test_bootstrap_refuses_diagnostic_weights(tmp_path):
    root = tmp_path / "models"
    with pytest.raises(ArtifactError, match="Test-fixture weights"):
        activate_release(root, artifact(tmp_path / "fixture", "test", "test_fixture"), "pd2")
    assert not root.exists()
