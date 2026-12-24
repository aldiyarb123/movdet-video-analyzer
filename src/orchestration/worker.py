"""Fixed internal validation/inspection commands; never executes request-provided code."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import shutil
from pathlib import Path

from src.data.aa_features import compatibility_key, read_feature_cache
from src.data.aa_labels import MANIFEST_COLUMNS, load_dataset

ROOT = Path(__file__).resolve().parents[2]


class DatasetBlocked(ValueError):
    """An actionable dataset prerequisite, rather than a crashed training job."""


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False), encoding="utf-8")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def input_fingerprint(attempt: Path) -> str:
    files = [{"path": str(p.relative_to(attempt)), "sha256": sha256(p)}
             for p in sorted((attempt / "input").rglob("*")) if p.is_file()]
    return hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()


def resolve_input(value: str, config_path: Path) -> Path:
    path = Path(value).expanduser()
    if path.is_absolute():
        return path.resolve()
    nearby = config_path.parent / path
    return (nearby if nearby.exists() else ROOT / path).resolve()


def source_config(config_path: Path) -> tuple[dict, Path]:
    if not config_path.is_file():
        raise DatasetBlocked("MOVDET_LAB_DATA_CONFIG must point to an existing local JSON data config.")
    cfg = read_json(config_path)
    if not isinstance(cfg, dict):
        raise DatasetBlocked("The local data config must be a JSON object.")
    if cfg.get("data_kind") != "real_rgb":
        raise DatasetBlocked("Real training requires data_kind=real_rgb in the local data config; fixture or unverified data is diagnostic only.")
    if not isinstance(cfg.get("manifest"), str):
        raise DatasetBlocked("The local data config needs a manifest path.")
    horizons = cfg.get("horizons_s")
    if not isinstance(horizons, list) or not horizons or any(
        isinstance(h, bool) or not isinstance(h, (int, float)) or not math.isfinite(h) or h <= 0
        for h in horizons
    ) or horizons != sorted(set(horizons)) or not set(horizons) <= {0.5, 1.0, 2.0}:
        raise DatasetBlocked("horizons_s must be a sorted unique subset of the artifact-supported horizons 0.5, 1.0 and 2.0 seconds.")
    if cfg.get("primary_horizon_s") not in horizons:
        raise DatasetBlocked("primary_horizon_s must be one of horizons_s.")
    manifest = resolve_input(cfg["manifest"], config_path)
    if not manifest.is_file():
        raise DatasetBlocked("The configured dataset manifest is missing; prepare RGB feature caches and reviewed labels first.")
    return cfg, manifest


def validate_manifest(manifest: Path, *, require_real: bool) -> dict:
    with manifest.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if not set(MANIFEST_COLUMNS) <= set(reader.fieldnames or []):
            raise DatasetBlocked("Dataset manifest is missing required columns: " + ", ".join(MANIFEST_COLUMNS))
        rows = list(reader)
    if not rows:
        raise DatasetBlocked("Dataset manifest is empty; add independent train and validation RGB recordings.")
    for row in rows:
        label_path = manifest.parent / row["label_path"]
        if not label_path.is_file():
            raise DatasetBlocked(f"Recording {row['source_video_id']}: label file is missing.")
        label = read_json(label_path)
        if label.get("reviewed") is not True:
            raise DatasetBlocked(f"Recording {row['source_video_id']}: labels/track IDs need explicit reviewed=true before training.")
        if any(a.get("annotation_status") == "review_required" for a in label.get("annotations", [])):
            raise DatasetBlocked(f"Recording {row['source_video_id']}: finish annotation review before training.")
    recordings, report = load_dataset(manifest)
    if report.errors:
        raise DatasetBlocked("Dataset schema or session split validation failed: " + "; ".join(report.errors[:8]))
    rgb = [r for r in recordings if r.modality == "rgb"]
    missing = {"train", "val"} - {r.split for r in rgb}
    if missing:
        raise DatasetBlocked("Independent RGB recording/session splits are required: missing " + ", ".join(sorted(missing)))
    schemas = set()
    for rec in rgb:
        cache = read_feature_cache(rec.features_path, rec.source_video_id)
        if require_real and str(cache.schema.get("ultralytics_version", "")).lower() in {"test", "fixture", "synthetic"}:
            raise DatasetBlocked("Synthetic feature caches cannot be used in the real profile; select diagnostic instead.")
        schemas.add(compatibility_key(cache.schema))
        if cache.schema.get("pose_model") != "yolo11n-pose.pt":
            raise DatasetBlocked("The current GRU artifact contract requires the yolo11n-pose.pt pose model.")
        for frame in cache.frames:
            for candidate in frame.get("candidates", []):
                if any(type(m) is not bool for m in candidate["mask"]) or any(
                    isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in candidate["values"]
                ):
                    raise DatasetBlocked(f"Recording {rec.source_video_id}: features need finite numeric values and boolean masks.")
        if cache.last_timestamp <= cache.history_s:
            raise DatasetBlocked(f"Recording {rec.source_video_id}: feature history is too short to build windows.")
    if len(schemas) != 1:
        raise DatasetBlocked("RGB feature caches must share the same extractor, feature order and pose configuration.")
    for split in ("train", "val"):
        if not any(e.positive and e.confirmed for r in rgb if r.split == split for e in r.events):
            raise DatasetBlocked(f"The {split} split needs at least one confirmed positive action event.")
    split_summary = {}
    for split in sorted({r.split for r in rgb}):
        examples = [r for r in rgb if r.split == split]
        events = [event for recording in examples for event in recording.events]
        split_summary[split] = {
            "recordings": len(examples), "session_count": len({r.session_id for r in examples}),
            "annotations": len(events),
            "confirmed_positive_actions": {
                action: sum(event.action == action and event.positive and event.confirmed for event in events)
                for action in ("pickup", "handover")
            },
            "no_event_annotations": sum(event.action == "no_event" for event in events),
            "cancelled_annotations": sum(event.outcome == "cancelled" for event in events),
            "ambiguous_annotations": sum(not event.confirmed or event.outcome == "ambiguous" for event in events),
        }
    return {"recordings": len(recordings), "rgb_recordings": len(rgb),
            "splits": {s: sum(r.split == s for r in rgb) for s in sorted({r.split for r in rgb})},
            "split_summary": split_summary,
            "annotation_counting_note": "RGB source annotation counts before windowing. No-event, cancelled and ambiguous counts may overlap; they are not background-window counts. Test recordings remain reserved for independent evaluation.",
            "annotations": sum(len(r.events) for r in recordings), "ambiguous_annotations": len(report.ambiguous),
            "reviewed": True, "session_split_validation": "passed"}


def real_readiness(config_path: str | None) -> dict:
    if not config_path:
        return {"ready": False, "reason": "Set MOVDET_LAB_DATA_CONFIG to a local real_rgb data config with reviewed labels and independent train/val sessions."}
    try:
        _, manifest = source_config(Path(config_path).expanduser().resolve())
        summary = validate_manifest(manifest, require_real=True)
        return {"ready": True, "reason": "Dataset prerequisites passed. Training and independent quality review are still required.", "dataset": summary}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return {"ready": False, "reason": str(exc)}


def snapshot(manifest: Path, destination: Path) -> Path:
    """Copy input bytes so later stages never re-read mutable user files."""
    destination.mkdir(parents=True, exist_ok=False)
    with manifest.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    identities = []
    for index, row in enumerate(rows):
        for field, suffix in (("label_path", ".json"), ("features_path", ".jsonl")):
            source = (manifest.parent / row[field]).resolve()
            if field == "features_path" and row["modality"] != "rgb" and not source.is_file():
                row[field] = f"unused/{index}{suffix}"
                continue
            target = destination / ("labels" if field == "label_path" else "features") / f"{index:05d}{suffix}"
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            row[field] = str(target.relative_to(destination))
            identities.append({"recording": row["source_video_id"], "kind": field, "sha256": sha256(target)})
    output = destination / "manifest.csv"
    with output.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=MANIFEST_COLUMNS)
        writer.writeheader()
        writer.writerows({k: row[k] for k in MANIFEST_COLUMNS} for row in rows)
    write_json(destination / "identity.json", {"files": identities, "manifest_sha256": sha256(output)})
    return output


def validate(run_dir: Path, attempt: Path) -> dict:
    private = read_json(run_dir / "private.json")
    profile = private["profile"]
    if profile == "diagnostic":
        from src.orchestration.diagnostic import write_fixture
        manifest = write_fixture(attempt / "input")
        cfg = {"data_kind": "synthetic_fixture", "horizons_s": [0.5, 1.0, 2.0], "primary_horizon_s": 1.0}
        summary = validate_manifest(manifest, require_real=False)
    else:
        if not private.get("data_config"):
            raise DatasetBlocked("Set MOVDET_LAB_DATA_CONFIG to an existing local real_rgb data config, then create a new run.")
        cfg, manifest = source_config(Path(private["data_config"]))
        # Configuration bytes were captured at run creation; later edits need a new run.
        if sha256(Path(private["data_config"])) != private.get("source_config_sha256"):
            raise DatasetBlocked("The local data config changed after run creation. Create a new run to freeze the new identity.")
        validate_manifest(manifest, require_real=True)
        manifest = snapshot(manifest, attempt / "input")
        summary = validate_manifest(manifest, require_real=True)
    cfg = {"data_kind": cfg["data_kind"], "horizons_s": cfg["horizons_s"],
           "primary_horizon_s": cfg["primary_horizon_s"], "manifest": str(manifest)}
    write_json(attempt / "data.base.json", cfg)
    return {**summary, "profile": profile, "purpose": "test_fixture" if profile == "diagnostic" else "training_candidate",
            "input_fingerprint": input_fingerprint(attempt), "data_config_sha256": sha256(attempt / "data.base.json"),
            "data_config": str((attempt / "data.base.json").relative_to(run_dir)),
            "held_out_test": "reserved; never used for tuning or the lab report"}


def inspect(run_dir: Path, attempt: Path) -> dict:
    state = read_json(run_dir / "run.json")
    training = run_dir / state["stages"]["train_gru"]["attempt_dir"]
    paths = sorted((training / "output").glob("*/results.json"))
    if len(paths) != 1:
        raise ValueError("Expected exactly one completed training result.")
    result = read_json(paths[0])
    model_dir = paths[0].parent
    artifact = model_dir / "artifact"
    # Validate the published schema directly. This is inspection, with no fixture
    # inference switch or invocation of the independent production evaluator.
    from src.vision.anticipation_artifact import ArtifactManifest
    manifest = ArtifactManifest.model_validate_json((artifact / "manifest.json").read_bytes()).model_dump()
    weights = artifact / "weights.pt"
    if sha256(weights) != result["artifact"]["weights_sha256"] or manifest["weights_sha256"] != sha256(weights):
        raise ValueError("Export checksum mismatch: artifact cannot be reviewed.")
    expected = "test_fixture" if state["profile"] == "diagnostic" else "trained"
    if manifest["purpose"] != expected or result["artifact_purpose"] != expected:
        raise ValueError("Export purpose does not match the run profile.")
    benchmark_dir = run_dir / state["stages"]["benchmark"]["attempt_dir"]
    baseline_paths = sorted((benchmark_dir / "output").glob("*/results.json"))
    if len(baseline_paths) != 1:
        raise ValueError("Expected exactly one validation baseline result.")
    baseline = read_json(baseline_paths[0])
    if baseline["reported_split"] != "val":
        raise ValueError("Only validation baseline reports belong in the lab inspection.")
    summary = {"profile": state["profile"], "purpose": expected, "reported_split": "val",
               "quality_claim": "Diagnostic execution only; real action quality is not measured." if expected == "test_fixture" else "Validation metrics only; independent held-out evaluation and review are required.",
               "test_split": "not used; reserved for independent evaluation",
               "deployed": False, "production_ready": False, "artifact_purpose": expected,
               "model_version": manifest["model_version"], "weights_sha256": sha256(weights),
               "architecture": result["selected_architecture"], "train_windows": result["train_windows"],
               "val_windows": result["val_windows"], "curves": read_json(model_dir / "curves.json"),
               "validation_metrics": {h: v["validation"] for h, v in result["horizons"].items()},
               "baseline_validation_metrics": {h: {name: value["report"]["events"] for name, value in models.items()}
                                               for h, models in baseline["horizons"].items()},
               "comparison_at_false_alert_budget": {h: v["comparison_at_false_alert_budget"] for h, v in result["horizons"].items()},
               "comparison_at_equal_false_alert_counts": {
                   h: v.get("comparison_at_equal_false_alert_counts", [])
                   for h, v in result["horizons"].items()
               },
               "validation_evidence": {
                   filename: str((model_dir / filename).relative_to(run_dir))
                   for filename in ("validation-operating-points.csv", "validation-operating-points.png",
                                    "validation-errors.json")
                   if (model_dir / filename).is_file()
               },
               "input_fingerprint": state["stages"]["validate_dataset"]["result"]["input_fingerprint"],
               "artifact": str(artifact.relative_to(run_dir))}
    write_json(attempt / "inspection.json", summary)
    return summary


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", required=True, type=Path)
    parser.add_argument("--attempt-dir", required=True, type=Path)
    parser.add_argument("--stage", required=True, choices=["validate_dataset", "inspect_results"])
    args = parser.parse_args(argv)
    try:
        result = validate(args.run_dir, args.attempt_dir) if args.stage == "validate_dataset" else inspect(args.run_dir, args.attempt_dir)
        write_json(args.attempt_dir / "stage-result.json", result)
        print(json.dumps(result, indent=2))
        return 0
    except DatasetBlocked as exc:
        write_json(args.attempt_dir / "stage-result.json", {"blocked": True, "reason": str(exc)})
        print(f"BLOCKED: {exc}")
        return 78
    except (OSError, ValueError, KeyError, TypeError) as exc:
        if args.stage != "validate_dataset":
            raise
        reason = f"Dataset input validation failed: {exc}. Correct the local data config, reviewed labels or complete feature caches before retrying."
        write_json(args.attempt_dir / "stage-result.json", {"blocked": True, "reason": reason})
        print(f"BLOCKED: {reason}")
        return 78


if __name__ == "__main__":
    raise SystemExit(main())
