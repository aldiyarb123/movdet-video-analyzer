"""Write the DIP-53 training cache.

Criterion 2: only RGB recordings processed by the shared DIP-52 extractor are
used; ``skeleton3d`` recordings (e.g. NTU Kinect skeletons) are skipped and
listed, never mixed in. All caches must have the same schema, feature order,
extractor config and pose model.
Criterion 3: ``meta.json`` stores the DIP-52 schema header (pose model,
Ultralytics version, config), git commit and per-recording split; the
normalisation is fitted on train windows only, using masks so that missing
measurements are ignored.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from src.data.aa_windows import Window


def git_commit() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def config_hash(config: dict) -> str:
    return hashlib.sha256(json.dumps(config, sort_keys=True).encode("utf-8")).hexdigest()[:12]


def masked_train_normalisation(windows: list[Window]) -> dict[str, list[float]]:
    train = [w for w in windows if w.split == "train"]
    if not train:
        raise ValueError("no train windows: normalisation cannot be computed")
    values = np.concatenate([w.values for w in train]).astype(np.float64)
    mask = np.concatenate([w.mask for w in train])
    count = mask.sum(axis=0)
    safe = np.maximum(count, 1)
    mean = np.where(mask, values, 0.0).sum(axis=0) / safe
    var = np.where(mask, (values - mean) ** 2, 0.0).sum(axis=0) / safe
    std = np.sqrt(var)
    std[(std < 1e-8) | (count == 0)] = 1.0
    mean[count == 0] = 0.0
    return {"mean": mean.tolist(), "std": std.tolist(), "valid_counts": count.astype(int).tolist()}


def write_split(path: Path, windows: list[Window], horizon_keys: list[str]) -> None:
    np.savez_compressed(
        path,
        values=np.stack([w.values for w in windows]),
        mask=np.stack([w.mask for w in windows]),
        **{f"label_{k}s": np.array(["" if w.labels[k] is None else w.labels[k] for w in windows])
           for k in horizon_keys},
        ambiguous=np.array([w.ambiguous for w in windows]),
        negative_tags=np.array([";".join(w.negative_tags) for w in windows]),
        source_video_id=np.array([w.source_video_id for w in windows]),
        object_id=np.array([w.object_id for w in windows]),
        person_ids=np.array([",".join(map(str, w.person_ids)) for w in windows]),
        frame_id=np.array([w.frame_id for w in windows]),
        issue_time_s=np.array([w.issue_time_s for w in windows]),
    )


def build_cache(
    windows: list[Window],
    horizon_keys: list[str],
    out_dir: Path,
    *,
    config: dict,
    feature_schema: dict,
    splits: dict[str, str],
    skipped_non_rgb: list[str],
    stats: dict,
    validation: dict,
) -> Path:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for split in sorted({w.split for w in windows}):
        write_split(out_dir / f"windows_{split}.npz", [w for w in windows if w.split == split], horizon_keys)
    meta = {
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "git_commit": git_commit(),
        "config": config,
        "config_hash": config_hash(config),
        "data_kind": config.get("data_kind", "unverified"),
        "feature_schema": {k: v for k, v in feature_schema.items() if k != "record_type"},
        "normalisation": masked_train_normalisation(windows),
        "splits": splits,
        "skipped_non_rgb": skipped_non_rgb,
        "validation": validation,
    }
    (out_dir / "meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), "utf-8")
    (out_dir / "stats.json").write_text(json.dumps(stats, indent=2, ensure_ascii=False), "utf-8")
    return out_dir
