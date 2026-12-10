"""Explicit synthetic artifacts for contract/runtime tests; never production weights."""
from __future__ import annotations

import hashlib
import json

from src.vision.interaction_features import FEATURE_NAMES, SCHEMA_VERSION, FeatureConfig


def metadata(config=None, *, labels=None, horizons=None):
    config = config or FeatureConfig(history_s=0.3)
    horizons = horizons or [1.0]
    return {"format_version": "motionscope-gru-v1", "purpose": "test_fixture",
            "model_version": "synthetic-fixture-v1", "schema_version": SCHEMA_VERSION,
            "feature_names": list(FEATURE_NAMES), "feature_config": config.to_dict(),
            "pose_model": "yolo11n-pose.pt", "pose_confidence": 0.25,
            "detector_model": "yolo11n.pt", "tracker": "bytetrack", "detection_confidence": 0.35,
            "labels": labels or ["none", "pickup", "handover"], "horizons_s": horizons,
            "architecture": {"hidden_size": 8, "num_layers": 1},
            "normalization": {"fit_split": "train", "mean": [0.0] * len(FEATURE_NAMES),
                              "std": [1.0] * len(FEATURE_NAMES)},
            "temperature": [1.0] * len(horizons),
            "thresholds": {"pickup": [0.6] * len(horizons), "handover": [0.6] * len(horizons)},
            "training": {"data_version": "synthetic-test-only", "split_version": "synthetic-test-only",
                         "run_id": "unit-test-not-trained"},
            "handover_target": "receiver_first_contact_during_confirmed_transfer"}


def write_manifest(path, data, weights=b"synthetic-not-torch"):
    path.mkdir(parents=True)
    (path / "weights.pt").write_bytes(weights)
    data = {**data, "weights_sha256": hashlib.sha256(weights).hexdigest()}
    (path / "manifest.json").write_text(json.dumps(data))
    return data
