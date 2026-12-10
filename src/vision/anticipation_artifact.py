"""Strict versioned artifact contract; no PyTorch import on ordinary API startup."""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
from pathlib import Path
from typing import Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .interaction_features import FEATURE_NAMES, SCHEMA_VERSION, FeatureConfig
from .pose_features import feature_options

ARTIFACT_VERSION = "motionscope-gru-v1"
MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\Z")


class ArtifactError(ValueError):
    """Stable public code/message; never echo private paths or checkpoint contents."""

    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Architecture(StrictModel):
    name: Literal["gru-window-v1"] = "gru-window-v1"
    hidden_size: int = Field(128, ge=1, le=512)
    num_layers: int = Field(2, ge=1, le=4)
    dropout: float = Field(0.0, ge=0, le=0.5)
    input_layout: Literal["normalized_values_then_masks"] = "normalized_values_then_masks"


class Normalization(StrictModel):
    fit_split: Literal["train"]
    mean: list[float] = Field(min_length=len(FEATURE_NAMES), max_length=len(FEATURE_NAMES))
    std: list[float] = Field(min_length=len(FEATURE_NAMES), max_length=len(FEATURE_NAMES))

    @model_validator(mode="after")
    def valid_scale(self):
        limit = np.finfo(np.float32).max
        if any(s < 1e-6 or s > limit for s in self.std) or any(abs(m) > limit for m in self.mean):
            raise ValueError("std must be >= 1e-6; use 1 for constant train features")
        return self


class TrainingProvenance(StrictModel):
    data_version: str = Field(min_length=1, max_length=160)
    split_version: str = Field(min_length=1, max_length=160)
    run_id: str = Field(min_length=1, max_length=160)


class ArtifactManifest(StrictModel):
    format_version: Literal["motionscope-gru-v1"]
    purpose: Literal["trained", "test_fixture"]
    model_version: str = Field(min_length=1, max_length=96, pattern=r"^[A-Za-z0-9_.-]+$")
    schema_version: str
    feature_names: list[str]
    feature_config: dict
    pose_model: Literal["yolo11n-pose.pt"]
    pose_confidence: float = Field(gt=0, le=1)
    detector_model: Literal["yolo11n.pt"]
    tracker: Literal["bytetrack", "botsort"]
    detection_confidence: float = Field(ge=0.05, le=0.95)
    labels: list[Literal["none", "pickup", "handover"]] = Field(min_length=3, max_length=3)
    horizons_s: list[float] = Field(min_length=1, max_length=3)
    architecture: Architecture
    normalization: Normalization
    temperature: list[float] = Field(min_length=1, max_length=3)
    thresholds: dict[str, list[float]]
    weights_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    training: TrainingProvenance
    handover_target: Literal["receiver_first_contact_during_confirmed_transfer"]

    @model_validator(mode="after")
    def compatible(self):
        if self.schema_version != SCHEMA_VERSION or self.feature_names != list(FEATURE_NAMES):
            raise ValueError("Feature version and ordered names must match interaction-v1")
        self.feature_config = FeatureConfig(**self.feature_config).to_dict()
        if len(set(self.labels)) != 3:
            raise ValueError("Labels must contain none, pickup and handover exactly once")
        if (self.horizons_s != sorted(set(self.horizons_s))
                or any(h not in (0.5, 1.0, 2.0) for h in self.horizons_s)):
            raise ValueError("Horizons must be a sorted unique subset of 0.5, 1 and 2 seconds")
        if len(self.temperature) != len(self.horizons_s) or any(not 0.05 <= t <= 20 for t in self.temperature):
            raise ValueError("One positive temperature per trained horizon is required")
        if set(self.thresholds) != {"pickup", "handover"} or any(
            len(v) != len(self.horizons_s) or any(not math.isfinite(t) or not 0 < t <= 1 for t in v)
            for v in self.thresholds.values()
        ):
            raise ValueError("Thresholds must contain one value in (0,1] per action/horizon")
        return self


def models_root(value=None):
    return Path(value if value is not None else os.environ.get("MOVDET_ANTICIPATION_MODELS", "models/anticipation"))


def artifact_path(root, model_id):
    if not isinstance(model_id, str) or MODEL_ID.fullmatch(model_id) is None:
        raise ArtifactError("invalid_model_id", "Model ID must be a configured directory name.")
    root = models_root(root).resolve()
    path = (root / model_id).resolve()
    if path.parent != root:
        raise ArtifactError("invalid_model_id", "Model must remain inside the configured model directory.")
    return path


def read_artifact(root, model_id, *, allow_test_fixture=False):
    path = artifact_path(root, model_id)
    manifest_path, weights = path / "manifest.json", path / "weights.pt"
    if not manifest_path.is_file():
        raise ArtifactError("model_not_found", "GRU model is not installed. Supply the DIP-57 artifact.")
    try:
        if manifest_path.stat().st_size > 262144:
            raise ValueError()
        manifest = ArtifactManifest.model_validate_json(manifest_path.read_bytes())
    except (OSError, ValueError, TypeError):
        raise ArtifactError("invalid_manifest", "GRU manifest is incompatible: check schema, ordered features, normalization, architecture and horizons.") from None
    if manifest.purpose != "trained" and not allow_test_fixture:
        raise ArtifactError("untrained_artifact", "Test-fixture weights cannot be used for production forecasts.")
    if not weights.is_file():
        raise ArtifactError("weights_missing", "GRU weights.pt is missing.")
    try:
        if weights.stat().st_size > 64 * 1024 * 1024:
            raise ValueError()
        digest = hashlib.sha256(weights.read_bytes()).hexdigest()
    except (OSError, ValueError):
        raise ArtifactError("invalid_weights", "GRU weights cannot be read or exceed the 64 MiB limit.") from None
    if digest != manifest.weights_sha256:
        raise ArtifactError("weights_hash_mismatch", "GRU weights do not match the manifest SHA-256.")
    return path, manifest


def validate_runtime(manifest, settings, requested_horizons):
    config, pose_model, confidence = feature_options(settings.get("features"))
    canonical = lambda value: json.loads(json.dumps(value))
    if (canonical(config.to_dict()) != canonical(FeatureConfig(**manifest.feature_config).to_dict())
            or pose_model != manifest.pose_model or confidence != manifest.pose_confidence
            or settings.get("tracker", "bytetrack") != manifest.tracker
            or settings.get("confidence", 0.35) != manifest.detection_confidence
            or settings.get("model", "yolo11n.pt") != manifest.detector_model):
        raise ArtifactError("incompatible_extractor", "Runtime detector/pose/feature settings differ from the trained artifact.")
    if (not requested_horizons or len(set(requested_horizons)) != len(requested_horizons)
            or not set(requested_horizons) <= set(manifest.horizons_s)):
        raise ArtifactError("unsupported_horizon", "Requested horizon is not available in this GRU artifact.")


def encode_windows(windows, normalization):
    """The SAME encoding for train/evaluation/inference; missing standardized values are zero."""
    values = np.asarray([w.values for w in windows], dtype=np.float32)
    masks = np.asarray([w.mask for w in windows])
    if masks.dtype != np.bool_:
        raise ValueError("Feature masks must be boolean")
    if values.ndim != 3 or values.shape != masks.shape or values.shape[-1] != len(FEATURE_NAMES):
        raise ValueError("Expected B x T x 149 values and matching masks")
    if not np.isfinite(values).all():
        raise ValueError("Feature values must be finite, including masked entries")
    mean, std = np.asarray(normalization.mean, np.float32), np.asarray(normalization.std, np.float32)
    normalized = np.where(masks, (values - mean) / std, 0).astype(np.float32)
    encoded = np.concatenate((normalized, masks.astype(np.float32)), axis=-1)
    if not np.isfinite(encoded).all():
        raise ValueError("Feature normalization overflowed")
    return encoded
