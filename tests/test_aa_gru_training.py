"""DIP-57: reproducible GRU training, imbalance, validation-only selection, DIP-58 artifact."""

import json

import numpy as np
import pytest

torch = pytest.importorskip("torch")  # ML dependencies: requirements-ml.txt

from aa_helpers import N, handover, pickup, write_dataset  # noqa: E402
from src.data import aa_build  # noqa: E402
from src.evaluation.aa_baseline import WRISTS  # noqa: E402
from src.training import aa_gru  # noqa: E402
from src.vision.anticipation_artifact import read_artifact  # noqa: E402
from src.vision.gru_model import ActionGRU  # noqa: E402


def approach(contacts, people=(1,)):
    def cands(i, t):
        values, speed, dist = [0.5] * N, 0.0, 0.6
        for c in contacts:
            if c - 2.0 <= t < c:
                dist, speed = 0.05 * (c - t), 0.05
        for d, v in WRISTS:
            values[d], values[v] = 0.9, 0.0
        values[WRISTS[0][0]], values[WRISTS[0][1]] = dist, speed
        return [{"object_id": 3, "person_ids": list(people), "object_class": "backpack",
                 "values": values, "mask": [True] * N, "data_quality": [], "history_count": 30,
                 "ready": True}]
    return cands


def make_run(tmp_path, *, test_contacts=(12.0,), seed=13):
    manifest = write_dataset(tmp_path / "data", [
        {"vid": "S1_R1", "split": "train",
         "annotations": [pickup("S1_R1", 6.0, 6.8), pickup("S1_R1", 14.0, 14.8)],
         "features": {"candidates": approach([6.0, 14.0])}},
        {"vid": "S4_R1", "split": "train", "annotations": [handover("S4_R1", 9.0, 10.0, 10.6)],
         "features": {"candidates": approach([10.0], people=(1, 2))}},
        {"vid": "S2_R1", "split": "val",
         "annotations": [pickup("S2_R1", 8.0, 8.8), pickup("S2_R1", 15.0, 15.8)],
         "features": {"candidates": approach([8.0, 15.0])}},
        {"vid": "S3_R1", "split": "test",
         "annotations": [pickup("S3_R1", c, c + 0.8) for c in test_contacts],
         "features": {"candidates": approach(list(test_contacts))}},
    ])
    data_cfg = tmp_path / "aa.json"
    data_cfg.write_text(json.dumps({"manifest": str(manifest), "cache_dir": str(tmp_path / "cache"),
                                    "horizons_s": [0.5, 1.0, 2.0], "primary_horizon_s": 1.0}))
    assert aa_build.main(["--config", str(data_cfg)]) == 0
    cfg = json.loads(open("config/aa_gru.example.json", encoding="utf-8").read())
    cfg.update({"data_config": str(data_cfg), "output_dir": str(tmp_path / "runs"), "seed": seed,
                "hidden_size_grid": [8], "num_layers_grid": [1, 2], "epochs": 4, "patience": 2,
                "batch_size": 32, "max_distance_grid": [0.1]})
    path = tmp_path / "gru.json"
    path.write_text(json.dumps(cfg))
    assert aa_gru.main(["--config", str(path)]) == 0
    (run,) = list((tmp_path / "runs").iterdir())
    return run, json.loads((run / "results.json").read_text(encoding="utf-8"))


def test_run_saves_curves_results_comparison_and_valid_artifact(tmp_path):
    run, r = make_run(tmp_path)
    curves = json.loads((run / "curves.json").read_text())
    assert curves and {"epoch", "train_loss", "val_loss"} <= set(curves[0])
    assert (run / "curves.csv").is_file() and (run / "report.md").is_file()
    assert (run / "validation-operating-points.csv").is_file()
    assert (run / "validation-operating-points.png").read_bytes().startswith(b"\x89PNG")
    errors = json.loads((run / "validation-errors.json").read_text())
    assert errors["split"] == "val" and errors["purpose"] == "test_fixture"
    assert errors["run_id"] == r["run_id"]
    assert set(r["horizons"]) == {"0.5", "1", "2"}
    for h in r["horizons"].values():
        assert set(h["validation"]) >= {"pickup", "handover", "all"}
        comp = h["comparison_at_false_alert_budget"]
        assert {"gru", "distance_velocity", "logistic_regression"} <= set(comp)
        equal = h["comparison_at_equal_false_alert_counts"]
        assert equal
        for point in equal:
            assert {m["false_alerts"] for m in point["models"].values()} == {point["false_alerts"]}
            assert all(type(m["alerts_enabled"]) is bool for m in point["models"].values())
    assert len(r["architecture_search"]) == 2  # 1 and 2 layers compared on validation
    assert "not used" in r["test_split"]

    _, manifest = read_artifact(run, "artifact", allow_test_fixture=True)
    assert manifest.purpose == "test_fixture" and manifest.horizons_s == [0.5, 1.0, 2.0]
    assert manifest.labels == ["none", "pickup", "handover"]
    assert manifest.normalization.fit_split == "train"
    assert set(manifest.thresholds) == {"pickup", "handover"}
    arch = manifest.architecture
    model = ActionGRU(arch.hidden_size, arch.num_layers, 3, 3, arch.dropout)
    state = torch.load(run / "artifact" / "weights.pt", weights_only=True)
    model.load_state_dict(state, strict=True)
    assert model.gru.bidirectional is False  # unidirectional: past observations only


def test_training_is_reproducible(tmp_path):
    _, a = make_run(tmp_path / "a")
    _, b = make_run(tmp_path / "b")
    assert a["artifact"]["weights_sha256"] == b["artifact"]["weights_sha256"]
    for key in ("git_commit", "artifact", "config", "data", "reproduce", "run_id"):  # paths differ
        a.pop(key), b.pop(key)
    assert a == b


def test_test_split_does_not_change_the_model(tmp_path):
    _, a = make_run(tmp_path / "a", test_contacts=(12.0,))
    _, b = make_run(tmp_path / "b", test_contacts=(4.0, 12.0, 17.0))
    assert a["artifact"]["weights_sha256"] == b["artifact"]["weights_sha256"]
    assert a["horizons"] == b["horizons"]


def test_class_weights_upweight_rare_events():
    y = np.array([[0]] * 90 + [[1]] * 9 + [[2]] * 1)
    w = aa_gru.class_weights(y)
    assert w[2] > w[1] > w[0]


def test_unobserved_and_ambiguous_labels_are_ignored():
    class S:
        labels = {"1": np.array(["pickup", "", "none", "handover"])}
        ambiguous = np.array([False, False, False, True])

        def __len__(self):
            return 4

    y = aa_gru.targets(S(), ["1"])
    assert y[:, 0].tolist() == [1, aa_gru.IGNORE, 0, aa_gru.IGNORE]


def test_temperature_calibration_reduces_overconfidence():
    rng = np.random.default_rng(0)
    y = rng.integers(0, 3, 300)
    logits = rng.normal(size=(300, 3)) * 8  # confident but random
    assert aa_gru.fit_temperature(logits, y) > 1.0


def test_runtime_decision_rule_matches_dip58():
    class S:
        person_ids = np.array(["1", "1,2"])

    probs = np.array([[0.1, 0.1, 0.8], [0.1, 0.1, 0.8]])
    actions, scores = aa_gru.decisions(probs, S())
    assert actions.tolist() == ["none", "handover"]  # handover needs a second person
    assert scores.tolist() == [0.0, 0.8]
