"""Validation operating points and model-error review outputs for DIP-70 and DIP-71."""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from urllib.parse import quote

import numpy as np

from src.evaluation.aa_metrics import event_metrics, match_events


def operating_points(scores, make_alerts, events, horizon, grouping, hours):
    """Retain the best tested point per exact false-alert count.

    The score grid samples up to 101 quantiles plus an explicit alert-off
    point, so a missing count is never interpolated or reported as achieved.
    """
    levels = set(np.quantile(scores, np.linspace(0, 1, 101)).tolist()) if len(scores) else set()
    best = {}
    for threshold in sorted(levels | {2.0}):
        alerts = [] if threshold == 2.0 else make_alerts(threshold)
        metrics = event_metrics(alerts, events, horizon, grouping, hours)["all"]
        count = metrics["false_alerts"]
        if count not in best or metrics["true_positive"] >= best[count]["true_positive"]:
            best[count] = {"threshold": float(threshold), "alerts_enabled": threshold != 2.0, **metrics}
    return best


def exact_comparison(by_model):
    common = set.intersection(*(set(points) for points in by_model.values()))
    return [{"false_alerts": count, "models": {name: points[count] for name, points in by_model.items()}}
            for count in sorted(common)]


def error_cases(alerts, events, horizon, grouping):
    _, _, missed, false_groups = match_events(alerts, events, horizon, grouping)
    cases = [
        ("missed_event", e.source_video_id, e.object_id, sorted(e.person_ids), e.action, e.target_time_s)
        for e in missed
    ]
    cases += [("false_alert", *group.key, group.first) for group in false_groups]
    return [
        {
            "kind": kind, "source_video_id": source, "object_track_id": obj, "person_track_ids": list(people),
            "action": action, "time_s": time, "clip_start_s": max(0.0, time - horizon - 1.0),
            "clip_end_s": time + 2.0, "clip_url": None, "viewer_url": None,
            "review_status": "needs_review", "observed_cause": None,
        }
        for kind, source, obj, people, action, time in sorted(cases, key=lambda case: (case[1], case[-1], case[0]))
    ]


def link_cases(report, jobs):
    """Bind optional sample job IDs from the same untrimmed source recordings."""
    for cases in report["horizons"].values():
        for case in cases:
            job = jobs.get(case["source_video_id"])
            if job:
                encoded = quote(job, safe="")
                start, end = case["clip_start_s"], case["clip_end_s"]
                case["clip_url"] = f"/api/jobs/{encoded}/video#t={start:.3f},{end:.3f}"
                case["viewer_url"] = f"/#/jobs/{encoded}?t={case['time_s']:.3f}"
    return report


def write_evidence(out, results, comparisons, errors):
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import pyplot as plt

    fields = ("horizon_s", "model", "false_alerts", "false_alerts_per_hour", "events",
              "true_positive", "false_negative", "event_recall", "precision", "threshold", "alerts_enabled")
    with (out / "validation-operating-points.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for horizon, by_model in comparisons.items():
            for name, points in by_model.items():
                for count in sorted(points):
                    writer.writerow({"horizon_s": horizon, "model": name, **points[count]})
    fig, axes = plt.subplots(1, len(comparisons), figsize=(4.3 * len(comparisons), 3.7), squeeze=False,
                             layout="constrained")
    try:
        for ax, (horizon, by_model) in zip(axes[0], comparisons.items(), strict=True):
            for name, points in by_model.items():
                measured = sorted((n, p["event_recall"]) for n, p in points.items()
                                  if p["event_recall"] is not None)
                ax.scatter([x for x, _ in measured], [y for _, y in measured], label=name, alpha=0.7)
            ax.set(title=f"Horizon {horizon} s", xlabel="False alerts on validation footage",
                   ylabel="Event recall", ylim=(-0.03, 1.03))
            ax.legend(fontsize="small")
        fig.suptitle(f"Validation operating points · {results['artifact_purpose']}")
        fig.savefig(out / "validation-operating-points.png", dpi=160)
    finally:
        plt.close(fig)

    report = {"format": "motionscope-model-errors-v1", "run_id": results["run_id"],
              "purpose": results["artifact_purpose"], "split": "val",
              "operating_point": "GRU artifact's per-action thresholds", "horizons": errors}
    (out / "validation-errors.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description="Link validation errors to the original video jobs.")
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--jobs", required=True, type=Path, help="JSON object mapping source IDs to matching job IDs")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    report = json.loads(args.report.read_text(encoding="utf-8"))
    jobs = json.loads(args.jobs.read_text(encoding="utf-8"))
    args.out.write_text(json.dumps(link_cases(report, jobs), indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
