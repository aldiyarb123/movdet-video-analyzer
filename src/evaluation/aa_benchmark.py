"""Reproducible baseline benchmark for action anticipation (DIP-54).

    # development: tune on validation, report validation
    python -m src.evaluation.aa_benchmark --config config/aa_benchmark.example.json
    # final: thresholds still tuned on validation only, report the test split once
    python -m src.evaluation.aa_benchmark --config config/aa_benchmark.example.json --report test

Inputs come from the DIP-53 cache built with the same data config, so the
baselines use the same features, split and event definitions as the GRU.
Continuous normal footage (split ``continuous``) is never used for tuning and
is always reported as false alerts per hour.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import numpy as np

from src.data.aa_cache import config_hash, git_commit
from src.data.aa_features import read_feature_cache
from src.data.aa_labels import load_dataset
from src.evaluation.aa_baseline import (DistanceVelocityBaseline, LogisticBaseline,
                                        candidate_action)
from src.evaluation.aa_metrics import Alert, TargetEvent, event_metrics, window_metrics

MATCHING_RULES = (
    "Forecast at t with horizon H matches an event whose target time is in (t, t+H]; same video, "
    "action and object track; pickup person or handover receiver must be in the candidate. "
    "Pickup target = contact_time; handover target = receiver_contact_time. Alerts of the same "
    "video/object/people/action with gaps <= grouping_window_s form one group; a group matches at "
    "most one event and an event counts once. Unconfirmed events are not required and their "
    "matching alerts are not false alerts. Lead time is on the video timeline; effective lead "
    "time subtracts system_latency_s."
)


class Split:
    def __init__(self, path: Path):
        data = np.load(path)
        self.values, self.mask = data["values"], data["mask"]
        self.labels = {k[len("label_"):-1]: data[k] for k in data.files if k.startswith("label_")}
        self.ambiguous = data["ambiguous"]
        self.video = data["source_video_id"]
        self.object_id = data["object_id"]
        self.person_ids = data["person_ids"]
        self.time = data["issue_time_s"]
        self.action = np.array([candidate_action(p) for p in self.person_ids])

    def __len__(self) -> int:
        return len(self.time)

    def alerts(self, scores: np.ndarray, threshold: float) -> list[Alert]:
        return [
            Alert(str(self.video[i]), int(self.object_id[i]),
                  tuple(int(p) for p in str(self.person_ids[i]).split(",") if p),
                  str(self.action[i]), float(self.time[i]))
            for i in np.flatnonzero(scores >= threshold)
        ]


def load_events_and_hours(data_config: dict) -> tuple[dict, dict]:
    recordings, report = load_dataset(Path(data_config["manifest"]))
    if not report.ok:
        raise SystemExit("annotations are invalid; rebuild the DIP-53 cache first:\n  "
                         + "\n  ".join(report.errors))
    events: dict[str, list[TargetEvent]] = {}
    hours: dict[str, float] = {}
    for rec in recordings:
        if rec.modality != "rgb":
            continue
        cache = read_feature_cache(rec.features_path, rec.source_video_id)
        hours[rec.split] = hours.get(rec.split, 0.0) + cache.last_timestamp / 3600
        for ev in rec.events:
            if ev.positive:
                events.setdefault(rec.split, []).append(TargetEvent(
                    rec.source_video_id, ev.action, ev.object_track, ev.person_tracks,
                    ev.receiver_track, float(ev.target_time), ev.confirmed))
    return events, hours


def make_model(name: str, max_distance: float | None = None):
    if name == "distance_velocity":
        return DistanceVelocityBaseline(max_distance=max_distance)
    if name == "logistic_regression":
        return LogisticBaseline()
    raise ValueError(f"unknown model {name}")


def threshold_grid(scores: np.ndarray, quantiles: int) -> list[float]:
    positive = scores[scores > 0]
    if positive.size == 0:
        return [1.0]
    return sorted(set(np.quantile(positive, np.linspace(0, 1, quantiles)).round(6).tolist()))


def tune(name, train: Split, val: Split, h: str, val_events, val_hours, bench) -> dict:
    """Choose model parameters and threshold by event F1 on validation only."""

    keep = (train.labels[h] != "") & ~train.ambiguous
    y = (train.labels[h][keep] != "none").astype(int)
    if y.sum() == 0:
        raise SystemExit(f"horizon {h}s: no positive train windows")
    distances = bench["max_distance_grid"] if name == "distance_velocity" else [None]
    best = None
    for dist in distances:
        model = make_model(name, dist).fit(train.values[keep], train.mask[keep], y)
        scores = model.score(val.values, val.mask)
        for thr in threshold_grid(scores, bench["threshold_quantiles"]):
            m = event_metrics(val.alerts(scores, thr), val_events, float(h),
                              bench["grouping_window_s"], val_hours)["all"]
            key = (m["f1"] or 0.0, -m["false_alerts"], thr)
            if best is None or key > best[0]:
                best = (key, model, thr, m)
    _, model, thr, m = best
    return {"model": model, "threshold": thr, "validation_all": m}


def evaluate(model, thr, split: Split, h: str, events, footage_hours, bench) -> dict:
    scores = model.score(split.values, split.mask)
    keep = (split.labels[h] != "") & ~split.ambiguous
    y_pred = np.where(scores >= thr, split.action, "none")
    return {
        "events": event_metrics(split.alerts(scores, thr), events, float(h),
                                bench["grouping_window_s"], footage_hours,
                                bench["system_latency_s"]),
        "windows": window_metrics(list(split.labels[h][keep]), list(y_pred[keep])),
        "footage_hours": footage_hours,
    }


def fmt(value, digits: int = 3) -> str:
    return "-" if value is None else f"{value:.{digits}f}"


def report_markdown(results: dict) -> str:
    lines = [f"# DIP-54 baseline benchmark ({results['reported_split']})", "",
             f"Data cache: `{results['data']['cache_dir']}`, git `{results['git_commit']}`", "",
             "| Horizon | Model | Action | Events | Recall | Precision | F1 | False alerts/h | "
             "Median lead s | Continuous FA/h |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for h, models in results["horizons"].items():
        for name, r in models.items():
            cont = r.get("continuous")
            for action in ("pickup", "handover", "all"):
                e = r["report"]["events"][action]
                lead = e["median_video_lead_time_s"]
                cfa = cont["events"][action]["false_alerts_per_hour"] if cont else None
                lines.append(
                    f"| {h} s | {name} | {action} | {e['events']} | {fmt(e['event_recall'])} | "
                    f"{fmt(e['precision'])} | {fmt(e['f1'])} | {fmt(e['false_alerts_per_hour'], 2)} | "
                    f"{fmt(lead, 2)} | {fmt(cfa, 2)} |")
    lines += ["", "Matching/deduplication: " + MATCHING_RULES]
    return "\n".join(lines) + "\n"


def run(config_path: Path, report_split: str) -> int:
    bench = json.loads(Path(config_path).read_text(encoding="utf-8"))
    data_config = json.loads(Path(bench["data_config"]).read_text(encoding="utf-8"))
    cache_dir = Path(data_config["cache_dir"]) / config_hash(data_config)
    meta_path = cache_dir / "meta.json"
    if not meta_path.is_file():
        print(f"DIP-53 cache not found: {cache_dir}. Run python -m src.data.aa_build first.",
              file=sys.stderr)
        return 1
    splits = {p.stem.removeprefix("windows_"): Split(p) for p in sorted(cache_dir.glob("windows_*.npz"))}
    missing = {"train", "val", report_split} - set(splits)
    if missing:
        print(f"missing splits in the cache: {sorted(missing)}", file=sys.stderr)
        return 1
    events, hours = load_events_and_hours(data_config)
    meta = json.loads(meta_path.read_text(encoding="utf-8"))

    results = {
        "reported_split": report_split,
        "git_commit": git_commit(),
        "benchmark_config": bench,
        "data": {"cache_dir": str(cache_dir), "config_hash": meta["config_hash"],
                 "cache_git_commit": meta["git_commit"], "feature_schema": meta["feature_schema"]},
        "matching_rules": MATCHING_RULES,
        "reproduce": [f"python -m src.data.aa_build --config {bench['data_config']}",
                      f"python -m src.evaluation.aa_benchmark --config {config_path} --report {report_split}"],
        "horizons": {},
    }
    for h in sorted(splits["train"].labels, key=float):
        results["horizons"][h] = {}
        for name in bench["models"]:
            tuned = tune(name, splits["train"], splits["val"], h, events.get("val", []),
                         hours.get("val", 0.0), bench)
            entry = {
                "params": tuned["model"].params(),
                "threshold": tuned["threshold"],
                "validation_all": tuned["validation_all"],
                "report": evaluate(tuned["model"], tuned["threshold"], splits[report_split], h,
                                   events.get(report_split, []), hours.get(report_split, 0.0), bench),
            }
            if "continuous" in splits:
                entry["continuous"] = evaluate(tuned["model"], tuned["threshold"], splits["continuous"],
                                               h, [], hours.get("continuous", 0.0), bench)
            results["horizons"][h][name] = entry

    digest = hashlib.sha256(json.dumps([bench, meta["config_hash"], report_split],
                                       sort_keys=True).encode()).hexdigest()[:12]
    out = Path(bench["output_dir"]) / digest
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(json.dumps(results, indent=2, ensure_ascii=False), "utf-8")
    (out / "report.md").write_text(report_markdown(results), "utf-8")
    print(report_markdown(results))
    print(f"results written to {out}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--report", default="val", choices=["val", "test"],
                        help="split to report; tuning always uses validation")
    args = parser.parse_args(argv)
    return run(args.config, args.report)


if __name__ == "__main__":
    raise SystemExit(main())
