"""DIP-69: registry of installed GRU artifacts with activation history and rollback.

State lives next to the artifacts in ``<models_root>/registry.json``:

    {"active": "<model_id>" | null,
     "history": [{"model_id", "model_version", "weights_sha256", "activated_at", "action"}]}

Writes are atomic (temporary file in the same directory + ``os.replace``) and serialized by a
process-local lock plus an advisory file lock, so concurrent requests cannot corrupt the file.
Without ``registry.json`` no model is active and jobs fall back to ``DEFAULT_MODEL_ID``.
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from src.vision.anticipation_artifact import ArtifactError, artifact_path, models_root, read_artifact
from src.vision.interaction_features import FEATURE_NAMES, SCHEMA_VERSION

try:  # POSIX only (the Docker image); Windows development keeps the thread lock.
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None

DEFAULT_MODEL_ID = "action-gru-v1"
REQUIRED_LABELS = ["none", "pickup", "handover"]
ALLOWED_HORIZONS = (0.5, 1.0, 2.0)
MAX_MANIFEST_BYTES = 262144  # same limit as read_artifact
MAX_WEIGHTS_BYTES = 64 * 1024 * 1024  # same limit as read_artifact
MAX_HISTORY = 200
REGISTRY_FILE = "registry.json"
LOCK_FILE = ".registry.lock"

_LOCK = threading.RLock()

# Public error code -> HTTP status; every other ArtifactError code is 422.
ERROR_STATUS = {"model_not_found": 404, "model_exists": 409, "no_previous_model": 409,
                "artifact_too_large": 413, "registry_unavailable": 503}


def _root(root) -> Path:
    return models_root(root)


@contextmanager
def registry_lock(root):
    """Serialize registry writes and installs inside this process and across workers."""
    root = _root(root)
    with _LOCK:
        root.mkdir(parents=True, exist_ok=True)
        if fcntl is None:
            yield
            return
        with open(root / LOCK_FILE, "a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)


# ---- compatibility -------------------------------------------------------------------------
def check_contract(raw) -> None:
    """Checks that need a specific public code; read_artifact performs the remaining ones."""
    if not isinstance(raw, dict):
        raise ArtifactError("invalid_manifest", "GRU manifest must be a JSON object.")
    if raw.get("schema_version") != SCHEMA_VERSION or raw.get("feature_names") != list(FEATURE_NAMES):
        raise ArtifactError("incompatible_feature_contract",
                            f"Manifest features must be {SCHEMA_VERSION} with all {len(FEATURE_NAMES)} "
                            "feature names in the runtime order.")
    if raw.get("labels") != REQUIRED_LABELS:
        raise ArtifactError("incompatible_class_order",
                            "Manifest labels must be exactly none, pickup, handover in this order.")
    horizons = raw.get("horizons_s")
    if (not isinstance(horizons, list) or not horizons
            or any(isinstance(h, bool) or h not in ALLOWED_HORIZONS for h in horizons)):
        raise ArtifactError("incompatible_horizons", "Manifest horizons must be a subset of 0.5, 1 and 2 seconds.")


def validate_artifact(root, model_id):
    """One compatibility check for upload and activation; returns the validated manifest."""
    path = artifact_path(root, model_id)
    manifest_path = path / "manifest.json"
    if not manifest_path.is_file():
        raise ArtifactError("model_not_found", "GRU model is not installed.")
    try:
        if manifest_path.stat().st_size > MAX_MANIFEST_BYTES:
            raise ValueError()
        raw = json.loads(manifest_path.read_bytes())
    except (OSError, ValueError):
        raise ArtifactError("invalid_manifest", "GRU manifest is not readable JSON within 256 KiB.") from None
    check_contract(raw)
    # Schema, extractor, normalization, SHA-256 of weights, size limit and purpose == "trained".
    _, manifest = read_artifact(root, model_id)
    return manifest


def describe(model_id, manifest) -> dict:
    """Public metadata; never a file system path."""
    return {"model_id": model_id, "model_version": manifest.model_version,
            "schema_version": manifest.schema_version, "labels": list(manifest.labels),
            "horizons_s": list(manifest.horizons_s), "weights_sha256": manifest.weights_sha256,
            "purpose": manifest.purpose, "score_kind": "softmax_score_not_verified_probability"}


# ---- state ---------------------------------------------------------------------------------
def load_state(root) -> dict:
    path = _root(root) / REGISTRY_FILE
    if not path.is_file():
        return {"active": None, "history": []}
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        if (not isinstance(state, dict) or not isinstance(state.get("history"), list)
                or not (state.get("active") is None or isinstance(state["active"], str))):
            raise ValueError()
    except (OSError, ValueError):
        raise ArtifactError("registry_unavailable", "The model registry state cannot be read.") from None
    return state


def write_state(root, state) -> None:
    """Atomic replace: readers see either the old or the new complete file."""
    root = _root(root)
    fd, tmp = tempfile.mkstemp(prefix=".registry-", suffix=".tmp", dir=root)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(state, handle, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, root / REGISTRY_FILE)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def active_model_id(root):
    return load_state(root)["active"]


def resolve_model_id(root, requested=None) -> str:
    """Explicit ID wins; otherwise the active model; otherwise the pre-DIP-69 default."""
    return requested or active_model_id(root) or DEFAULT_MODEL_ID


def resolve_settings(root, analysis):
    """Write the resolved model ID into AnalysisSettings when anticipation is enabled."""
    options = analysis.anticipation
    if not options.enabled or options.model_id:
        return analysis
    resolved = options.model_copy(update={"model_id": resolve_model_id(root)})
    return analysis.model_copy(update={"anticipation": resolved})


def resolved_model(analysis, manifest):
    """What a job/camera session records; None when anticipation is disabled."""
    if manifest is None or not analysis.anticipation.enabled:
        return None
    return {"model_id": analysis.anticipation.model_id, "model_version": manifest.model_version,
            "weights_sha256": manifest.weights_sha256}


def _entry(model_id, manifest, action) -> dict:
    return {"model_id": model_id, "model_version": manifest.model_version,
            "weights_sha256": manifest.weights_sha256,
            "activated_at": datetime.now(timezone.utc).isoformat(), "action": action}


def _activate_locked(root, model_id, action, expected_sha=None) -> dict:
    manifest = validate_artifact(root, model_id)
    if expected_sha is not None and manifest.weights_sha256 != expected_sha:
        raise ArtifactError("artifact_changed", "The installed artifact differs from the version in history.")
    state = load_state(root)
    entry = _entry(model_id, manifest, action)
    state["active"] = model_id
    state["history"] = (state["history"] + [entry])[-MAX_HISTORY:]
    write_state(root, state)
    return entry


def activate(root, model_id) -> dict:
    """Validate again, then make the model active. Any error leaves the state unchanged."""
    with registry_lock(root):
        return _activate_locked(root, model_id, "activate")


def rollback(root) -> dict:
    """Re-activate the most recent history entry whose model differs from the active one."""
    with registry_lock(root):
        state = load_state(root)
        current = state["active"]
        previous = next((e for e in reversed(state["history"])
                         if isinstance(e, dict) and e.get("model_id") != current), None)
        if current is None or previous is None:
            raise ArtifactError("no_previous_model", "There is no previous model version to roll back to.")
        return _activate_locked(root, previous["model_id"], "rollback", previous.get("weights_sha256"))


def active_info(root) -> dict:
    state = load_state(root)
    model_id = state["active"]
    if model_id is None:
        return {"active": None, "state": "model_unavailable"}
    entry = next((e for e in reversed(state["history"])
                  if isinstance(e, dict) and e.get("model_id") == model_id), {})
    info = {"active": model_id, "model_id": model_id, "model_version": entry.get("model_version"),
            "weights_sha256": entry.get("weights_sha256"), "activated_at": entry.get("activated_at"),
            "action": entry.get("action")}
    try:
        validate_artifact(root, model_id)
        info["state"] = "available"
    except ArtifactError as exc:  # e.g. files changed or removed by hand after activation
        info.update(state="unavailable", error_code=exc.code)
    return info


def history(root) -> list[dict]:
    return list(load_state(root)["history"])


# ---- install -------------------------------------------------------------------------------
def staging_dir(root) -> Path:
    """Hidden temporary directory inside models_root, so the final rename stays on one volume."""
    root = _root(root)
    root.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=".upload-", dir=root))


def install(root, model_id, staging: Path) -> dict:
    """Validate ``staging/<model_id>/{manifest.json,weights.pt}`` and rename it into place.

    The staging directory is always removed; on any error nothing is installed. Not activated.
    """
    try:
        destination = artifact_path(root, model_id)
        with registry_lock(root):
            if destination.exists():
                raise ArtifactError("model_exists", "A model with this ID is already installed; choose a new ID.")
            manifest = validate_artifact(staging, model_id)
            os.rename(staging / model_id, destination)
        return describe(model_id, manifest)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
