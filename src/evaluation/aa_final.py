"""Independent final evaluation of action anticipation (DIP-63).

    python -m src.evaluation.aa_final --config config/aa_final.example.json

Evaluates the frozen DIP-57 GRU artifact and the frozen DIP-54 baselines (both
selected on validation) on the test split and on continuous normal footage,
with the shared DIP-54 matching/deduplication rules. Nothing is tuned here:
thresholds come from the artifact and from the DIP-54 validation results.

The final test is evaluated once per (model, baseline, test data). A rerun, for
example a reproduction by another member, needs ``--rerun-reason`` and is logged.
"""

from __future__ import annotations

import argparse
import copy
import dataclasses
import hashlib
import json
import sys
from pathlib import Path
from statistics import mean, median

import numpy as np

from src.data.aa_cache import config_hash, git_commit
from src.data.aa_features import read_feature_cache
from src.data.aa_labels import load_dataset
from src.data.aa_provenance import training_fingerprint
from src.data.aa_windows import WindowSummary, build_windows
from src.evaluation.aa_baseline import DistanceVelocityBaseline, LogisticBaseline
from src.evaluation.aa_benchmark import MATCHING_RULES, Split
from src.evaluation.aa_metrics import Alert, TargetEvent, event_metrics
from src.vision.anticipation_artifact import read_artifact
from src.vision.interaction_features import FeatureConfig

LABELS = ["none", "pickup", "handover"]
QUALITY_FLAGS = ("possible_id_switch", "identity_history", "poor_visibility", "missing_pose",
                 "missing_detection", "ambiguous_pose_match", "time_gap", "sparse_history",
                 "inactive_candidate", "resolution_change")


def sha256_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# --------------------------------------------------------------------- models
class _Rows:
    def __init__(self, values, mask):
        self.values, self.mask = values, mask


class FrozenGRU:
    """Uses the DIP-58 runtime loader and decision rule; no thresholds are changed."""

    name = "gru"

    def __init__(self, root: Path, model_id: str):
        from src.vision.anticipation import LoadedGRU

        self.path, self.manifest = read_artifact(root, model_id)
        self.loaded = LoadedGRU(self.path, self.manifest, "cpu")

    def probabilities(self, values: np.ndarray, mask: np.ndarray) -> np.ndarray:
        out = []
        for start in range(0, len(values), 256):
            rows = [_Rows(v, m) for v, m in zip(values[start:start + 256], mask[start:start + 256])]
            out.append(self.loaded.scores(rows)[0])
        return np.concatenate(out) if out else np.zeros((0, len(self.manifest.horizons_s), 3))

    def alerts(self, split: Split, horizon: float) -> list[Alert]:
        j = self.manifest.horizons_s.index(horizon)
        probs = self.probabilities(split.values, split.mask)[:, j]
        result = []
        for i, p in enumerate(probs):
            k = int(p.argmax())
            label = self.manifest.labels[k]
            people = tuple(int(x) for x in str(split.person_ids[i]).split(",") if x)
            if label == "none" or (label == "handover" and len(people) < 2):
                continue
            if p[k] >= self.manifest.thresholds[label][j]:
                result.append(Alert(str(split.video[i]), int(split.object_id[i]), people, label,
                                    float(split.time[i])))
        return result


class FrozenBaseline:
    def __init__(self, name: str, entry: dict):
        self.name, self.threshold = name, entry["threshold"]
        params = entry["params"]
        if name == "distance_velocity":
            self.model = DistanceVelocityBaseline(max_distance=params["max_distance"])
        else:
            self.model = LogisticBaseline(l2=params["l2"])
            self.model.w_ = np.asarray(params["weights"])
            self.model.b_ = float(params["bias"])
            self.model.mean_ = np.asarray(params["feature_mean"])
            self.model.std_ = np.asarray(params["feature_std"])

    def alerts(self, split: Split, horizon: float) -> list[Alert]:
        return split.alerts(self.model.score(split.values, split.mask), self.threshold)


# ------------------------------------------------------------------ data side
def collect(data_config: dict):
    recordings, report = load_dataset(Path(data_config["manifest"]))
    if not report.ok:
        raise SystemExit("invalid annotations:\n  " + "\n  ".join(report.errors))
    base = Path(data_config["manifest"]).parent
    caches, events, hours, visibility = {}, {}, {}, {}
    for rec in recordings:
        if rec.modality != "rgb":
            continue
        cache = read_feature_cache(rec.features_path, rec.source_video_id)
        caches[rec.source_video_id] = (rec, cache)
        hours[rec.split] = hours.get(rec.split, 0.0) + cache.last_timestamp / 3600
        raw = json.loads((base / "labels" / f"{rec.source_video_id}.json").read_text(encoding="utf-8")) \
            if (base / "labels" / f"{rec.source_video_id}.json").is_file() else {"annotations": []}
        for ev, ann in zip(rec.events, raw["annotations"]):
            if ev.positive:
                target = TargetEvent(rec.source_video_id, ev.action, ev.object_track, ev.person_tracks,
                                     ev.receiver_track, float(ev.target_time), ev.confirmed)
                events.setdefault(rec.split, []).append(target)
                visibility[target] = ann.get("visibility", "unknown")
    return recordings, caches, events, hours, visibility


def test_manifest(recordings, data_config) -> list[dict]:
    base = Path(data_config["manifest"]).parent
    rows = []
    for rec in recordings:
        if rec.split not in ("test", "continuous"):
            continue
        label = base / "labels" / f"{rec.source_video_id}.json"
        rows.append({"source_video_id": rec.source_video_id, "session_id": rec.session_id,
                     "split": rec.split, "source": rec.source, "modality": rec.modality,
                     "label_sha256": sha256_file(label) if label.is_file() else None,
                     "features_sha256": sha256_file(rec.features_path) if rec.features_path.is_file() else None})
    return rows


# --------------------------------------------------------------------- audits
def audit(meta: dict, manifest, recordings, splits: dict[str, Split], cache_dir: Path) -> list[dict]:
    checks = []

    def check(name, ok, detail):
        checks.append({"check": name, "passed": bool(ok), "detail": detail})

    sessions: dict[str, set] = {}
    for rec in recordings:
        sessions.setdefault(rec.session_id, set()).add(rec.split)
    shared = sorted(s for s, sp in sessions.items() if len(sp) > 1)
    check("split_sessions_disjoint", not shared, f"sessions in several splits: {shared}")
    videos = {name: set(map(str, s.video)) for name, s in splits.items()}
    overlap = videos.get("test", set()) & (videos.get("train", set()) | videos.get("val", set()))
    check("split_test_videos_unseen", not overlap, f"test videos also in train/val: {sorted(overlap)}")

    norm = meta["normalisation"]
    std = [s if s >= 1e-6 else 1.0 for s in norm["std"]]
    same = (manifest.normalization.fit_split == "train"
            and np.allclose(manifest.normalization.mean, norm["mean"], atol=1e-6)
            and np.allclose(manifest.normalization.std, std, atol=1e-6))
    check("normalization_train_only", same, "artifact mean/std equal the DIP-53 train-only statistics")

    expected_data = f"{training_fingerprint(cache_dir, meta)[:32]}@{meta['git_commit'][:12]}"
    check("artifact_trained_on_this_data", manifest.training.data_version == expected_data,
          f"artifact {manifest.training.data_version} vs cache {expected_data}")
    same_extractor = (FeatureConfig(**manifest.feature_config).to_dict()
                      == FeatureConfig(**meta["feature_schema"]["config"]).to_dict()
                      and manifest.pose_model == meta["feature_schema"]["pose_model"])
    check("same_extractor_as_training", same_extractor, "feature config and pose model match the cache")
    return checks


def causality_check(gru: FrozenGRU, caches: dict, horizons, cut_fraction: float = 0.5) -> dict:
    """Replace every feature value after a cut time; forecasts issued up to the cut must not change."""

    compared, max_diff = 0, 0.0
    for vid, (rec, cache) in caches.items():
        if rec.split != "test" or not cache.frames:
            continue
        cut = cache.last_timestamp * cut_fraction
        changed_frames = copy.deepcopy(list(cache.frames))
        for fr in changed_frames:
            if fr["timestamp_s"] > cut:
                for c in fr.get("candidates", []):
                    c["values"] = [v + 37.0 for v in c["values"]]
        changed = dataclasses.replace(cache, frames=tuple(changed_frames))
        a = build_windows(rec, cache, horizons, WindowSummary())
        b = build_windows(rec, changed, horizons, WindowSummary())
        a = [w for w in a if w.issue_time_s <= cut]
        b = {(w.object_id, w.person_ids, w.issue_time_s): w for w in b if w.issue_time_s <= cut}
        if not a:
            continue
        b = [b[(w.object_id, w.person_ids, w.issue_time_s)] for w in a]
        pa = gru.probabilities(np.stack([w.values for w in a]), np.stack([w.mask for w in a]))
        pb = gru.probabilities(np.stack([w.values for w in b]), np.stack([w.mask for w in b]))
        compared += len(a)
        max_diff = max(max_diff, float(np.abs(pa - pb).max()))
    return {"check": "future_change_does_not_change_past_forecasts", "passed": compared > 0 and max_diff == 0.0,
            "detail": f"{compared} forecasts compared, max probability difference {max_diff}"}


# ----------------------------------------------------------------- robustness
def robustness(caches: dict, events: list[TargetEvent], visibility: dict, gru_matched: set) -> dict:
    flags, rows, not_ready, fps = {f: 0 for f in QUALITY_FLAGS}, 0, 0, {}
    for vid, (rec, cache) in caches.items():
        if rec.split not in ("test", "continuous"):
            continue
        if cache.last_timestamp > 0:
            fps[vid] = round(len(cache.frames) / cache.last_timestamp, 3)
        for fr in cache.frames:
            for c in fr.get("candidates", []):
                rows += 1
                not_ready += not c.get("ready", False)
                for f in c.get("data_quality", []):
                    if f in flags:
                        flags[f] += 1
    by_vis: dict[str, dict] = {}
    for ev in events:
        if not ev.confirmed:
            continue
        v = by_vis.setdefault(visibility.get(ev, "unknown"), {"events": 0, "anticipated": 0})
        v["events"] += 1
        v["anticipated"] += ev in gru_matched
    return {"candidate_rows": rows, "insufficient_data_rows": not_ready,
            "quality_flag_rows": flags, "feature_sample_rate_hz": fps,
            "gru_primary_recall_by_visibility": by_vis}


def matched_events(alerts, events, horizon, grouping) -> set:
    """Events anticipated by at least one alert (for the visibility breakdown)."""

    out = set()
    for ev in events:
        if event_metrics(alerts, [ev], horizon, grouping, 1.0)[ev.action]["true_positive"]:
            out.add(ev)
    return out


def latency_stats(path: str | None) -> dict | None:
    if not path:
        return None
    values = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            record = json.loads(line)
            values.append(float(record["system_latency_ms"]))
    if not values:
        return None
    ordered = sorted(values)
    p95 = ordered[min(len(ordered) - 1, int(np.ceil(0.95 * len(ordered))) - 1)]
    return {"count": len(values), "mean_ms": mean(values), "median_ms": median(values), "p95_ms": p95}


# ------------------------------------------------------------------------ run
def fmt(v, d=3):
    return "-" if v is None else f"{v:.{d}f}"


def control_label(passed) -> str:
    """DIP-80: manual controls that were not run (passed: null) are not failures."""
    return "PASS" if passed is True else "FAIL" if passed is False else "NOT RUN"


def report_md(r: dict) -> str:
    lat = r["latency"]
    lines = [f"# DIP-63 final evaluation ({r['run_key']})", "",
             f"Model `{r['versions']['model_version']}` (weights `{r['versions']['weights_sha256'][:12]}`), "
             f"data `{r['versions']['data_version']}`, git `{r['git_commit'][:12]}`.",
             "Latency: " + ("not measured" if lat is None else
                            f"median {lat['median_ms']:.0f} ms, p95 {lat['p95_ms']:.0f} ms (n={lat['count']})"), "",
             "| Horizon | Model | Action | Events | Early recall | Precision | False alerts/h (test) | "
             "False alerts/h (continuous) | Median lead s | Useful lead s |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for h, models in r["horizons"].items():
        for name, x in models.items():
            for a in ("pickup", "handover", "all"):
                t, c = x["test"][a], x["continuous"][a] if x["continuous"] else None
                lines.append(f"| {h} s | {name} | {a} | {t['events']} | {fmt(t['event_recall'])} | "
                             f"{fmt(t['precision'])} | {fmt(t['false_alerts_per_hour'], 2)} | "
                             f"{fmt(c['false_alerts_per_hour'], 2) if c else '-'} | "
                             f"{fmt(t['median_video_lead_time_s'], 2)} | {fmt(t['mean_effective_lead_time_s'], 2)} |")
    lines += ["", "## Checks", ""] + [f"- {'PASS' if c['passed'] else 'FAIL'} {c['check']}: {c['detail']}"
                                      for c in r["checks"]]
    lines += ["", "## Control scenarios", ""] + ([f"- {control_label(c.get('passed'))} {c['scenario']}: "
                                                  f"{c.get('observed', '')} ({c.get('evidence', '')})"
                                                  for c in r["controls"]] or ["- not run"])
    lines += ["", "## Supported conditions", ""] + [f"- {s}" for s in r["supported_conditions"]]
    lines += ["", "## Errors and limitations", ""] + ([f"- {e}" for e in r["errors"]] or ["- none recorded"])
    lines += ["", "Matching/deduplication: " + MATCHING_RULES]
    return "\n".join(lines) + "\n"


def run(config_path: Path, rerun_reason: str | None) -> int:
    cfg = json.loads(Path(config_path).read_text(encoding="utf-8"))
    data_cfg = json.loads(Path(cfg["data_config"]).read_text(encoding="utf-8"))
    cache_dir = Path(data_cfg["cache_dir"]) / config_hash(data_cfg)
    meta = json.loads((cache_dir / "meta.json").read_text(encoding="utf-8"))
    splits = {p.stem.removeprefix("windows_"): Split(p) for p in sorted(cache_dir.glob("windows_*.npz"))}
    if "test" not in splits:
        print("no test windows in the DIP-53 cache", file=sys.stderr)
        return 1

    gru = FrozenGRU(Path(cfg["model_root"]), cfg["model_id"])
    bench = json.loads(Path(cfg["baseline_results"]).read_text(encoding="utf-8"))
    errors = []
    if bench.get("reported_split") != "val":
        errors.append("baseline results were not produced on validation")
    if bench["data"]["config_hash"] != meta["config_hash"]:
        errors.append("baseline was tuned on a different data version")

    recordings, caches, events, hours, visibility = collect(data_cfg)
    tests = test_manifest(recordings, data_cfg)
    run_key = hashlib.sha256(json.dumps([gru.manifest.weights_sha256, sha256_file(cfg["baseline_results"]),
                                         tests, cfg["grouping_window_s"]], sort_keys=True).encode()).hexdigest()[:12]
    out = Path(cfg["output_dir"]) / run_key
    log = out / "runs.log"
    if (out / "results.json").exists() and not rerun_reason:
        print(f"final test already evaluated in {out}. Do not retune; to reproduce, pass "
              "--rerun-reason \"...\" (it is logged).", file=sys.stderr)
        return 1

    checks = audit(meta, gru.manifest, recordings, splits, cache_dir)
    horizons = tuple(float(h) for h in data_cfg["horizons_s"])
    checks.append(causality_check(gru, caches, horizons))
    lat = latency_stats(cfg.get("latency_records"))
    latency_s = lat["median_ms"] / 1000 if lat else 0.0
    if lat is None:
        errors.append("end-to-end latency not measured: useful lead time equals video lead time")

    results = {"run_key": run_key, "git_commit": git_commit(), "config": cfg, "horizons": {},
               "latency": lat, "checks": checks, "errors": errors, "test_manifest": tests,
               "matching_rules": MATCHING_RULES}
    primary = f"{cfg.get('primary_horizon_s', 1.0):g}"
    gru_primary_matched = set()
    for h in horizons:
        key = f"{h:g}"
        if h not in gru.manifest.horizons_s:
            errors.append(f"{key} s not in the artifact: not evaluated, no quality claimed")
            continue
        results["horizons"][key] = {}
        models = [gru] + [FrozenBaseline(n, bench["horizons"][key][n]) for n in cfg["baseline_models"]]
        for model in models:
            test_alerts = model.alerts(splits["test"], h)
            entry = {"test": event_metrics(test_alerts, events.get("test", []), h, cfg["grouping_window_s"],
                                           hours.get("test", 0.0), latency_s),
                     "continuous": None}
            if "continuous" in splits:
                entry["continuous"] = event_metrics(model.alerts(splits["continuous"], h), [], h,
                                                    cfg["grouping_window_s"], hours.get("continuous", 0.0),
                                                    latency_s)
            results["horizons"][key][model.name] = entry
            if model.name == "gru" and key == primary:
                gru_primary_matched = matched_events(test_alerts, events.get("test", []), h,
                                                     cfg["grouping_window_s"])
    results["robustness"] = robustness(caches, events.get("test", []), visibility, gru_primary_matched)
    controls_path = cfg.get("control_results")
    results["controls"] = json.loads(Path(controls_path).read_text(encoding="utf-8")) if controls_path else []
    results["supported_conditions"] = [
        "single static camera; recorded files and live camera through the same DIP-52 extractor",
        f"objects: {', '.join(FeatureConfig(**gru.manifest.feature_config).target_classes)}",
        f"horizons measured: {', '.join(f'{h:g} s' for h in gru.manifest.horizons_s)}",
        f"feature sampling {FeatureConfig(**gru.manifest.feature_config).sample_hz:g} Hz, "
        f"history {FeatureConfig(**gru.manifest.feature_config).history_s:g} s",
    ]
    results["versions"] = {"model_version": gru.manifest.model_version,
                           "weights_sha256": gru.manifest.weights_sha256,
                           "data_version": gru.manifest.training.data_version,
                           "baseline_results_sha256": sha256_file(cfg["baseline_results"]),
                           "feature_schema": meta["feature_schema"]["schema_version"]}
    results["reproduce"] = [f"python -m src.data.aa_build --config {cfg['data_config']}",
                            f"python -m src.evaluation.aa_final --config {config_path} "
                            "--rerun-reason \"reproduction by <name>\""]
    if any(not c["passed"] for c in checks):
        errors.append("one or more integrity checks failed: results must not be reported")

    out.mkdir(parents=True, exist_ok=True)
    reruns = []
    if (out / "results.json").exists():
        previous = json.loads((out / "results.json").read_text(encoding="utf-8"))
        same = previous["horizons"] == json.loads(json.dumps(results["horizons"]))
        reruns = previous.get("reruns", []) + [{"reason": rerun_reason, "identical_metrics": same}]
    results["reruns"] = reruns
    with log.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"git_commit": results["git_commit"], "rerun_reason": rerun_reason}) + "\n")
    (out / "results.json").write_text(json.dumps(results, indent=2, ensure_ascii=False), "utf-8")
    (out / "report.md").write_text(report_md(results), "utf-8")
    print(report_md(results))
    print(f"final evaluation written to {out}")
    return 1 if any(not c["passed"] for c in checks) else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--rerun-reason", default=None,
                        help="required to evaluate the same final test again (logged)")
    args = parser.parse_args(argv)
    return run(args.config, args.rerun_reason)


if __name__ == "__main__":
    raise SystemExit(main())
