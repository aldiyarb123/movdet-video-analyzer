"""Read and check DIP-52 feature caches (``features.jsonl``) for DIP-53.

A cache is accepted only if it starts with an ``interaction-v1`` schema record
whose ordered feature names match the published contract, its frames belong to
the expected recording with increasing time, and it ends with a complete
``end`` record. Partial caches from failed or cancelled jobs are rejected.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path

from src.vision.interaction_features import FEATURE_NAMES, SCHEMA_VERSION


class FeatureCacheError(ValueError):
    pass


@dataclass(frozen=True)
class FeatureCache:
    path: Path
    schema: dict
    frames: tuple[dict, ...]

    @property
    def steps(self) -> int:
        cfg = self.schema["config"]
        return max(2, math.ceil(cfg["history_s"] * cfg["sample_hz"]))  # same rule as DIP-52

    @property
    def history_s(self) -> float:
        return float(self.schema["config"]["history_s"])

    @property
    def sample_hz(self) -> float:
        return float(self.schema["config"]["sample_hz"])

    @property
    def max_window_span_s(self) -> float:
        # Allow sampling jitter in histories stored by the DIP-52 extractor.
        return self.history_s + 1.5 / self.sample_hz

    @property
    def last_timestamp(self) -> float:
        return float(self.frames[-1]["timestamp_s"]) if self.frames else 0.0


def cached_history_issue(history, steps: int, max_span_s: float) -> str | None:
    """Check that the actual cached rows can supply a complete past-only window."""
    if len(history) < steps:
        return "incomplete_cached_history"
    first = float(history[-steps][0]["timestamp_s"])
    last = float(history[-1][0]["timestamp_s"])
    if last - first > max_span_s:
        return "cached_history_span_exceeded"
    return None


def compatibility_key(schema: dict) -> str:
    """Fields that must be identical before caches can be mixed in one dataset."""

    return json.dumps(
        {
            "schema_version": schema.get("schema_version"),
            "feature_names": schema.get("feature_names"),
            "config": schema.get("config"),
            "pose_model": schema.get("pose_model"),
            "pose_confidence": schema.get("pose_confidence"),
        },
        sort_keys=True,
    )


def read_feature_cache(path: Path, source_video_id: str) -> FeatureCache:
    path = Path(path)
    if not path.is_file():
        raise FeatureCacheError(f"{path}: feature cache not found")
    lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if not lines:
        raise FeatureCacheError(f"{path}: empty file")
    records = [json.loads(ln) for ln in lines]

    schema = records[0]
    if schema.get("record_type") != "schema":
        raise FeatureCacheError(f"{path}: first record must be the schema record")
    if schema.get("schema_version") != SCHEMA_VERSION:
        raise FeatureCacheError(f"{path}: schema_version {schema.get('schema_version')!r} != {SCHEMA_VERSION}")
    if schema.get("feature_names") != list(FEATURE_NAMES):
        raise FeatureCacheError(f"{path}: feature names/order differ from the {SCHEMA_VERSION} contract")
    if "config" not in schema:
        raise FeatureCacheError(f"{path}: schema record has no extractor config")

    end = records[-1]
    if end.get("record_type") != "end" or end.get("complete") is not True:
        raise FeatureCacheError(f"{path}: no complete end record (partial cache)")
    frames = tuple(r for r in records[1:-1] if r.get("record_type") == "frame")
    if len(frames) != len(records) - 2:
        raise FeatureCacheError(f"{path}: unexpected record types between schema and end")
    if end.get("feature_frames") is not None and end["feature_frames"] != len(frames):
        raise FeatureCacheError(f"{path}: end record counts {end['feature_frames']} frames, found {len(frames)}")

    n = len(FEATURE_NAMES)
    prev_t, prev_id = float("-inf"), -1
    for fr in frames:
        if fr.get("source_id") != source_video_id:
            raise FeatureCacheError(f"{path}: frame {fr.get('frame_id')} belongs to {fr.get('source_id')!r}")
        if fr.get("schema_version") != SCHEMA_VERSION:
            raise FeatureCacheError(f"{path}: frame {fr.get('frame_id')} has another schema version")
        t, fid = float(fr["timestamp_s"]), int(fr["frame_id"])
        if t <= prev_t or fid <= prev_id:
            raise FeatureCacheError(f"{path}: frame ids/timestamps must increase (frame {fid})")
        prev_t, prev_id = t, fid
        for c in fr.get("candidates", []):
            if len(c["values"]) != n or len(c["mask"]) != n:
                raise FeatureCacheError(f"{path}: frame {fid} candidate has wrong feature length")
    return FeatureCache(path, schema, frames)
