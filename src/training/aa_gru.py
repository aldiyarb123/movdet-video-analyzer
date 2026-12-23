"""Train and select the GRU anticipation model (DIP-57).

    python -m src.training.aa_gru --config config/aa_gru.example.json

Reads the DIP-53 cache, trains the DIP-58 ``ActionGRU`` (unidirectional), selects
architecture, calibration (temperature per horizon) and per-action thresholds on
validation, compares the GRU with the DIP-54 baselines at the same false-alert
budget on validation, and exports a DIP-58 artifact. The test split is never
read here: it is reserved for independent evaluation (DIP-63).

Encoding is the DIP-58 ``encode_windows`` function, so training and inference
use identical inputs (train-only normalised values, then masks).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path

import numpy as np
import torch
from torch import nn

from src.data.aa_cache import config_hash, git_commit
from src.data.aa_provenance import training_data_kind, training_fingerprint
from src.evaluation.aa_benchmark import Split, load_events_and_hours, tune
from src.evaluation.aa_evidence import error_cases, exact_comparison, operating_points, write_evidence
from src.evaluation.aa_metrics import event_metrics
from src.vision.anticipation_artifact import Normalization, encode_windows
from src.vision.export_gru import export_artifact
from src.vision.gru_model import ActionGRU

LABELS = ["none", "pickup", "handover"]  # DIP-58 artifact order
IGNORE = -100


class _Rows:
    """Adapter so DIP-58 ``encode_windows`` can read cached arrays row by row."""

    def __init__(self, values, mask):
        self.values, self.mask = values, mask


def encode(split: Split, norm: Normalization) -> np.ndarray:
    return encode_windows([_Rows(v, m) for v, m in zip(split.values, split.mask)], norm)


def targets(split: Split, horizon_keys: list[str], exclude_ambiguous: bool = True) -> np.ndarray:
    """(n, horizons) class indices; unobserved future or ambiguous -> ignored."""

    y = np.full((len(split), len(horizon_keys)), IGNORE, dtype=np.int64)
    for j, h in enumerate(horizon_keys):
        labels = split.labels[h]
        for i, label in enumerate(labels):
            if label and not (exclude_ambiguous and split.ambiguous[i]):
                y[i, j] = LABELS.index(str(label))
    return y


def class_weights(y: np.ndarray) -> torch.Tensor:
    """Inverse square-root frequency over train labels (all horizons), mean 1; handles imbalance."""

    counts = np.array([(y == k).sum() for k in range(len(LABELS))], dtype=float)
    weights = np.where(counts > 0, 1.0 / np.sqrt(np.maximum(counts, 1)), 0.0)
    weights = weights / weights[weights > 0].mean()
    return torch.tensor(weights, dtype=torch.float32)


def seed_everything(seed: int) -> None:
    torch.manual_seed(seed)
    np.random.seed(seed)
    torch.use_deterministic_algorithms(True)
    torch.set_num_threads(1)


def loss_fn(logits, y, weights):
    ce = nn.CrossEntropyLoss(weight=weights, ignore_index=IGNORE, reduction="sum")
    valid = (y != IGNORE).sum().clamp(min=1)
    return ce(logits.reshape(-1, logits.shape[-1]), y.reshape(-1)) / valid


def train_one(cfg: dict, arch: dict, x_tr, y_tr, x_va, y_va, weights) -> tuple[ActionGRU, list[dict]]:
    seed_everything(cfg["seed"])
    model = ActionGRU(arch["hidden_size"], arch["num_layers"], y_tr.shape[1], len(LABELS), arch["dropout"])
    optimiser = torch.optim.Adam(model.parameters(), lr=cfg["learning_rate"], weight_decay=cfg["weight_decay"])
    generator = torch.Generator().manual_seed(cfg["seed"])
    xt, yt = torch.from_numpy(x_tr), torch.from_numpy(y_tr)
    xv, yv = torch.from_numpy(x_va), torch.from_numpy(y_va)
    best_state, best_loss, patience, curves = None, math.inf, 0, []
    for epoch in range(1, cfg["epochs"] + 1):
        model.train()
        order = torch.randperm(len(xt), generator=generator)
        total, batches = 0.0, 0
        for start in range(0, len(order), cfg["batch_size"]):
            idx = order[start:start + cfg["batch_size"]]
            optimiser.zero_grad()
            loss = loss_fn(model(xt[idx]), yt[idx], weights)
            loss.backward()
            nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimiser.step()
            total, batches = total + loss.item(), batches + 1
        model.eval()
        with torch.no_grad():
            val_loss = loss_fn(model(xv), yv, weights).item()
        curves.append({"epoch": epoch, "train_loss": total / max(batches, 1), "val_loss": val_loss})
        if val_loss < best_loss - 1e-6:
            best_loss, patience = val_loss, 0
            best_state = {k: v.detach().clone() for k, v in model.state_dict().items()}
        else:
            patience += 1
            if patience >= cfg["patience"]:
                break
    model.load_state_dict(best_state)
    model.eval()
    return model, curves


def logits_of(model, x: np.ndarray) -> np.ndarray:
    with torch.no_grad():
        return model(torch.from_numpy(x)).numpy()


def fit_temperature(logits: np.ndarray, y: np.ndarray) -> float:
    """Temperature in [0.05, 20] minimising validation NLL for one horizon."""

    keep = y != IGNORE
    if not keep.any():
        return 1.0
    z, t = logits[keep], y[keep]
    best = (math.inf, 1.0)
    for temp in np.exp(np.linspace(math.log(0.05), math.log(20.0), 121)):
        s = z / temp
        s = s - s.max(1, keepdims=True)
        nll = -(s[np.arange(len(t)), t] - np.log(np.exp(s).sum(1))).mean()
        best = min(best, (nll, float(temp)))
    return round(best[1], 6)


def probabilities(logits: np.ndarray, temps: list[float]) -> np.ndarray:
    s = logits / np.asarray(temps)[None, :, None]
    s = s - s.max(-1, keepdims=True)
    e = np.exp(s)
    return e / e.sum(-1, keepdims=True)


def decisions(probs_h: np.ndarray, split: Split) -> tuple[np.ndarray, np.ndarray]:
    """DIP-58 runtime rule: argmax label; handover needs two people; score = its probability."""

    label = probs_h.argmax(-1)
    score = probs_h[np.arange(len(label)), label]
    two_people = np.array([len(str(p).split(",")) >= 2 for p in split.person_ids])
    valid = (label != 0) & ~((label == 2) & ~two_people)
    actions = np.array([LABELS[k] for k in label])
    return np.where(valid, actions, "none"), np.where(valid, score, 0.0)


def alerts_for(split: Split, actions, scores, threshold_by_action: dict[str, float]):
    from src.evaluation.aa_metrics import Alert

    out = []
    for i, (a, s) in enumerate(zip(actions, scores)):
        if a != "none" and s >= threshold_by_action[a]:
            out.append(Alert(str(split.video[i]), int(split.object_id[i]),
                             tuple(int(p) for p in str(split.person_ids[i]).split(",") if p), str(a),
                             float(split.time[i])))
    return out


def tune_thresholds(split, actions, scores, events, h, hours, grouping) -> dict[str, float]:
    """Per action, the threshold in (0, 1] with the best validation event F1 (ties: fewer alerts)."""

    chosen = {}
    for action in ("pickup", "handover"):
        grid = sorted({round(float(s), 4) for s in scores[actions == action] if s > 0} | {0.5, 0.99})
        best = None
        for thr in grid:
            thr = min(max(thr, 1e-4), 1.0)
            m = event_metrics(alerts_for(split, actions, scores, {action: thr, **{
                a: 2.0 for a in ("pickup", "handover") if a != action}}),
                [e for e in events if e.action == action], h, grouping, hours)[action]
            key = (m["f1"] or 0.0, -m["false_alerts"], thr)
            if best is None or key > best[0]:
                best = (key, thr)
        chosen[action] = best[1]
    return chosen


def compare_at_budget(cfg, split, gru_actions, gru_scores, h_key, events, hours, bench):
    horizon = float(h_key)
    grouping = cfg["grouping_window_s"]
    budget = cfg["false_alert_budget_per_hour"]
    by_model = {
        "gru": operating_points(
            gru_scores[gru_actions != "none"],
            lambda t: alerts_for(split, gru_actions, gru_scores, {"pickup": t, "handover": t}),
            events, horizon, grouping, hours,
        ),
    }
    for name in bench["models"]:
        model = tune(name, cfg["_train"], split, h_key, events, hours, bench)["model"]
        scores = model.score(split.values, split.mask)
        by_model[name] = operating_points(
            scores[scores > 0], lambda t: split.alerts(scores, t), events, horizon, grouping, hours,
        )
    under_budget = {name: {count: point for count, point in points.items()
                           if point["false_alerts_per_hour"] <= budget + 1e-9}
                    for name, points in by_model.items()}
    budget_comparison = {
        "budget_false_alerts_per_hour": budget, "split": "val",
        **{name: max(points.values(), key=lambda p: (p["true_positive"], -p["false_alerts"]))
           for name, points in under_budget.items()},
    }
    return budget_comparison, exact_comparison(under_budget), by_model


def run(config_path: Path) -> int:
    cfg = json.loads(Path(config_path).read_text(encoding="utf-8"))
    data_cfg = json.loads(Path(cfg["data_config"]).read_text(encoding="utf-8"))
    cache = Path(data_cfg["cache_dir"]) / config_hash(data_cfg)
    if not (cache / "meta.json").is_file():
        print(f"DIP-53 cache not found: {cache}. Run python -m src.data.aa_build first.", file=sys.stderr)
        return 1
    meta = json.loads((cache / "meta.json").read_text(encoding="utf-8"))
    for split in ("train", "val"):
        if not (cache / f"windows_{split}.npz").is_file():
            print(f"missing {split} windows in {cache}", file=sys.stderr)
            return 1
    train, val = Split(cache / "windows_train.npz"), Split(cache / "windows_val.npz")
    data_kind = training_data_kind(meta)
    data_fingerprint = training_fingerprint(cache, meta)
    artifact_purpose = "trained" if data_kind == "real_rgb" else "test_fixture"
    run_id = hashlib.sha256(json.dumps([cfg, data_fingerprint], sort_keys=True).encode()).hexdigest()[:12]
    out = Path(cfg["output_dir"]) / run_id
    if (out / "artifact").exists():
        raise FileExistsError("This training run already has an immutable artifact; choose a new model_version or output_dir.")
    events, hours = load_events_and_hours(data_cfg)
    val_events, val_hours = events.get("val", []), hours.get("val", 0.0)
    horizon_keys = sorted(train.labels, key=float)
    horizons = [float(h) for h in horizon_keys]

    norm = Normalization(fit_split="train", mean=meta["normalisation"]["mean"],
                         std=[s if s >= 1e-6 else 1.0 for s in meta["normalisation"]["std"]])
    x_tr, x_va = encode(train, norm), encode(val, norm)
    y_tr, y_va = targets(train, horizon_keys), targets(val, horizon_keys)
    weights = class_weights(y_tr)

    candidates = []
    for hidden in cfg["hidden_size_grid"]:
        for layers in cfg["num_layers_grid"]:
            arch = {"hidden_size": hidden, "num_layers": layers, "dropout": cfg["dropout"] if layers > 1 else 0.0}
            model, curves = train_one(cfg, arch, x_tr, y_tr, x_va, y_va, weights)
            logits = logits_of(model, x_va)
            temps = [fit_temperature(logits[:, j], y_va[:, j]) for j in range(len(horizons))]
            probs = probabilities(logits, temps)
            per_h = {}
            for j, h in enumerate(horizon_keys):
                acts, scores = decisions(probs[:, j], val)
                thr = tune_thresholds(val, acts, scores, val_events, float(h), val_hours, cfg["grouping_window_s"])
                metrics = event_metrics(alerts_for(val, acts, scores, thr), val_events, float(h),
                                        cfg["grouping_window_s"], val_hours)
                per_h[h] = {"thresholds": thr, "temperature": temps[j], "validation": metrics,
                            "_acts": acts, "_scores": scores}
            primary = per_h[f"{cfg['primary_horizon_s']:g}"]["validation"]["all"]
            candidates.append({"arch": arch, "model": model, "curves": curves, "per_h": per_h,
                               "score": (primary["f1"] or 0.0, -min(c["val_loss"] for c in curves))})
    best = max(candidates, key=lambda c: c["score"])

    out.mkdir(parents=True, exist_ok=True)

    bench = {"models": cfg["baselines"], "grouping_window_s": cfg["grouping_window_s"],
             "system_latency_s": 0.0, "max_distance_grid": cfg["max_distance_grid"],
             "threshold_quantiles": 41}
    cfg_for_compare = {**cfg, "_train": train}
    results = {
        "run_id": run_id, "git_commit": git_commit(), "config": cfg, "seed": cfg["seed"],
        "data": {"cache_dir": str(cache), "config_hash": meta["config_hash"],
                 "data_kind": data_kind, "content_fingerprint": data_fingerprint,
                 "cache_git_commit": meta["git_commit"], "feature_schema": meta["feature_schema"]},
        "class_weights": dict(zip(LABELS, weights.tolist())),
        "train_windows": len(train), "val_windows": len(val),
        "ambiguous_windows_excluded": {"train": int(train.ambiguous.sum()), "val": int(val.ambiguous.sum())},
        "architecture_search": [{"architecture": c["arch"], "primary_val_f1": c["score"][0],
                                 "best_val_loss": -c["score"][1]} for c in candidates],
        "selected_architecture": best["arch"],
        "artifact_purpose": artifact_purpose,
        "horizons": {},
        "test_split": "not used (reserved for DIP-63 independent evaluation)",
    }
    comparisons, errors = {}, {}
    for h in horizon_keys:
        p = best["per_h"][h]
        budget, equal_counts, comparisons[h] = compare_at_budget(
            cfg_for_compare, val, p["_acts"], p["_scores"], h, val_events, val_hours, bench,
        )
        errors[h] = error_cases(
            alerts_for(val, p["_acts"], p["_scores"], p["thresholds"]),
            val_events, float(h), cfg["grouping_window_s"],
        )
        results["horizons"][h] = {
            "temperature": p["temperature"], "thresholds": p["thresholds"], "validation": p["validation"],
            "comparison_at_false_alert_budget": budget,
            "comparison_at_equal_false_alert_counts": equal_counts,
        }
    (out / "curves.json").write_text(json.dumps(best["curves"], indent=2), "utf-8")
    (out / "curves.csv").write_text("epoch,train_loss,val_loss\n" + "".join(
        f"{c['epoch']},{c['train_loss']:.6f},{c['val_loss']:.6f}\n" for c in best["curves"]), "utf-8")

    schema = meta["feature_schema"]
    split_version = hashlib.sha256(json.dumps(meta["splits"], sort_keys=True).encode()).hexdigest()[:16]
    metadata = {
        "format_version": "motionscope-gru-v1", "purpose": artifact_purpose,
        "model_version": f"{cfg['model_version']}-{run_id}",
        "schema_version": schema["schema_version"], "feature_names": schema["feature_names"],
        "feature_config": schema["config"], "pose_model": schema["pose_model"],
        "pose_confidence": schema["pose_confidence"], "detector_model": cfg["detector_model"],
        "tracker": cfg["tracker"], "detection_confidence": cfg["detection_confidence"],
        "labels": LABELS, "horizons_s": horizons, "architecture": best["arch"],
        "normalization": norm.model_dump(),
        "temperature": [best["per_h"][h]["temperature"] for h in horizon_keys],
        "thresholds": {a: [best["per_h"][h]["thresholds"][a] for h in horizon_keys] for a in ("pickup", "handover")},
        "training": {"data_version": f"{data_fingerprint[:32]}@{meta['git_commit'][:12]}",
                     "split_version": split_version, "run_id": run_id},
        "handover_target": "receiver_first_contact_during_confirmed_transfer",
    }
    artifact = out / "artifact"
    manifest = export_artifact(best["model"].state_dict(), metadata, artifact)
    results["artifact"] = {"path": str(artifact), "model_version": manifest.model_version,
                           "weights_sha256": manifest.weights_sha256}
    results["reproduce"] = [f"python -m src.data.aa_build --config {cfg['data_config']}",
                            f"python -m src.training.aa_gru --config {config_path}"]
    (out / "results.json").write_text(json.dumps(results, indent=2, ensure_ascii=False, default=float), "utf-8")
    write_evidence(out, results, comparisons, errors)
    (out / "report.md").write_text(report(results), "utf-8")
    print(report(results))
    print(f"run written to {out}")
    return 0


def _f(v, d=3):
    return "-" if v is None else f"{v:.{d}f}"


def report(r: dict) -> str:
    lines = [f"# DIP-57 GRU training run {r['run_id']} (validation only)", "",
             f"Data kind: {r['data']['data_kind']}; artifact purpose: {r['artifact_purpose']}. "
             + ("Diagnostic output; real action quality is not measured." if r["artifact_purpose"] != "trained"
                else "Real RGB data declaration; independent quality evaluation is still required."), "",
             f"Selected architecture: {r['selected_architecture']}", "",
             "| Horizon | Action | Events | Recall | Precision | F1 | Threshold | Temperature |",
             "|---|---|---|---|---|---|---|---|"]
    for h, x in r["horizons"].items():
        for a in ("pickup", "handover", "all"):
            m = x["validation"][a]
            thr = x["thresholds"].get(a)
            lines.append(f"| {h} s | {a} | {m['events']} | {_f(m['event_recall'])} | {_f(m['precision'])} | "
                         f"{_f(m['f1'])} | {_f(thr)} | {x['temperature']:.3f} |")
    lines += ["", f"Recall at the same false-alert budget (validation):", "",
              "| Horizon | Budget FA/h | GRU | " + " | ".join(r["config"]["baselines"]) + " |",
              "|---|---|---|" + "---|" * len(r["config"]["baselines"])]
    for h, x in r["horizons"].items():
        c = x["comparison_at_false_alert_budget"]
        lines.append(f"| {h} s | {c['budget_false_alerts_per_hour']} | {_f(c['gru']['event_recall'])} | "
                     + " | ".join(_f(c[b]["event_recall"]) for b in r["config"]["baselines"]) + " |")
    lines += ["", "Equal false-alert counts and thresholds: validation-operating-points.csv and results.json.",
              "Comparison chart: validation-operating-points.png.",
              "GRU review cases: validation-errors.json.",
              "", "Test split: not used here (reserved for DIP-63)."]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    return run(parser.parse_args(argv).config)


if __name__ == "__main__":
    raise SystemExit(main())
