"""Install and activate the explicitly selected release artifact before the API starts."""
from __future__ import annotations

import os
import shutil
from pathlib import Path

from src.backend import model_registry as registry
from src.backend.config import Settings
from src.vision.anticipation import LoadedGRU
from src.vision.anticipation_artifact import ArtifactError, artifact_path


def activate_release(root: Path, source: Path, model_id: str) -> None:
    destination = artifact_path(root, model_id)
    manifest = registry.validate_artifact(source.parent, source.name)
    # Check that the state dict really loads on the CPU used by the release image.
    LoadedGRU(source, manifest, "cpu")

    if not destination.exists():
        staging = registry.staging_dir(root)
        try:
            staged_model = staging / model_id
            staged_model.mkdir()
            for filename in ("manifest.json", "weights.pt"):
                shutil.copyfile(source / filename, staged_model / filename)
            registry.install(root, model_id, staging)
        except ArtifactError as exc:
            if exc.code != "model_exists":
                raise
        finally:
            shutil.rmtree(staging, ignore_errors=True)

    if registry.validate_artifact(root, model_id) != manifest:
        raise ArtifactError("release_id_conflict", "This model ID belongs to another artifact. Choose a new release model ID.")
    if registry.active_model_id(root) != model_id:
        registry.activate(root, model_id)


def main() -> None:
    source = os.environ.get("MOVDET_RELEASE_ARTIFACT")
    if source:
        activate_release(Settings().anticipation_models_root, Path(source),
                         os.environ.get("MOVDET_RELEASE_MODEL_ID", registry.DEFAULT_MODEL_ID))


if __name__ == "__main__":
    main()
