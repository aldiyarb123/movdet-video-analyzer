"""Content identity and explicit data origin for the training/runtime handoff."""
from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

DATA_KINDS = frozenset({"real_rgb", "synthetic_fixture", "unverified"})


def training_data_kind(meta):
    declared = meta.get("data_kind", meta.get("config", {}).get("data_kind", "unverified"))
    # Our known test caches must remain diagnostic even if a copied config claims real data.
    version = str(meta.get("feature_schema", {}).get("ultralytics_version", "")).lower()
    if version in {"test", "synthetic", "fixture"}:
        return "synthetic_fixture"
    return declared if isinstance(declared, str) and declared in DATA_KINDS else "unverified"


def split_fingerprint(path: Path) -> str:
    """Stream NPY members (including shape/dtype), ignoring NPZ ZIP timestamps."""
    digest = hashlib.sha256()
    with zipfile.ZipFile(path) as archive:
        for name in sorted(archive.namelist()):
            header = name.encode()
            digest.update(len(header).to_bytes(8, "big"))
            digest.update(header)
            digest.update(archive.getinfo(name).file_size.to_bytes(8, "big"))
            with archive.open(name) as member:
                while chunk := member.read(65536):
                    digest.update(chunk)
    return digest.hexdigest()


def training_fingerprint(cache: Path, meta: dict) -> str:
    """Training identity uses train/validation only; never read the held-out test file."""
    payload = {"splits": {s: split_fingerprint(cache / f"windows_{s}.npz") for s in ("train", "val")},
               "normalization": meta["normalisation"], "feature_schema": meta["feature_schema"],
               "data_kind": training_data_kind(meta)}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, allow_nan=False).encode()).hexdigest()
