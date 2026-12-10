"""Rebuild the DIP-53 windows, statistics and cache with one command.

    python -m src.data.aa_build --config config/aa.example.json

Nothing is written if a label file, the manifest or a feature cache is invalid
(exit code 1).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from src.data.aa_cache import build_cache, config_hash
from src.data.aa_features import FeatureCacheError, compatibility_key, read_feature_cache
from src.data.aa_labels import load_dataset
from src.data.aa_windows import WindowSummary, build_windows, horizon_key, window_stats
from src.data.aa_provenance import DATA_KINDS


def run(config_path: Path) -> int:
    config = json.loads(Path(config_path).read_text(encoding="utf-8"))
    data_kind = config.get("data_kind", "unverified")
    if not isinstance(data_kind, str) or data_kind not in DATA_KINDS:
        print("data_kind must be real_rgb, synthetic_fixture or unverified", file=sys.stderr)
        return 1
    horizons = tuple(float(h) for h in config["horizons_s"])
    recordings, report = load_dataset(Path(config["manifest"]))
    errors = list(report.errors)

    caches, skipped = {}, []
    for rec in recordings:
        if rec.modality != "rgb":
            skipped.append(rec.source_video_id)
            continue
        try:
            caches[rec.source_video_id] = read_feature_cache(rec.features_path, rec.source_video_id)
        except FeatureCacheError as exc:
            errors.append(str(exc))
    if len({compatibility_key(c.schema) for c in caches.values()}) > 1:
        errors.append("feature caches were produced with different schemas/configs/pose models")
    if not caches and not errors:
        errors.append("no RGB recordings with feature caches")
    if errors:
        print(f"{len(errors)} error(s):", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    summary = WindowSummary()
    windows = [
        w for rec in recordings if rec.source_video_id in caches
        for w in build_windows(rec, caches[rec.source_video_id], horizons, summary)
    ]
    stats = window_stats(windows, horizons, summary)
    out_dir = Path(config["cache_dir"]) / config_hash(config)
    build_cache(
        windows,
        [horizon_key(h) for h in horizons],
        out_dir,
        config=config,
        feature_schema=next(iter(caches.values())).schema,
        splits={r.source_video_id: r.split for r in recordings},
        skipped_non_rgb=skipped,
        stats=stats,
        validation={
            "recordings": len(recordings),
            "annotations": sum(len(r.events) for r in recordings),
            "ambiguous_annotations": report.ambiguous,
        },
    )
    print(json.dumps(stats, indent=2, ensure_ascii=False))
    print(f"ambiguous annotations: {len(report.ambiguous)}; skipped non-RGB: {skipped}")
    print(f"cache written to {out_dir}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    return run(parser.parse_args(argv).config)


if __name__ == "__main__":
    raise SystemExit(main())
