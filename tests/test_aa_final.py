"""DIP-63: frozen final evaluation, integrity checks, causality, once-only test evaluation."""

import json
import shutil

import pytest

torch = pytest.importorskip("torch")  # ML dependencies: requirements-ml.txt

from aa_helpers import N, handover, pickup, write_dataset  # noqa: E402
from src.data import aa_build  # noqa: E402
from src.evaluation import aa_benchmark, aa_final  # noqa: E402
from src.evaluation.aa_baseline import WRISTS  # noqa: E402
from src.training import aa_gru  # noqa: E402
from src.vision.anticipation_artifact import ArtifactError  # noqa: E402


@pytest.fixture(autouse=True)
def diagnostic_artifacts_only_in_tests(monkeypatch):
    """Exercise synthetic evaluation without permitting fixtures in the application."""
    production_reader = aa_final.read_artifact
    def diagnostic_reader(*args, **kwargs):
        return production_reader(*args, **kwargs, allow_test_fixture=True)
    monkeypatch.setattr(aa_final, 'read_artifact', diagnostic_reader)


def approach(contacts, people=(1,), poor_after=None):
    def cands(i, t):
        values, speed, dist = [0.5] * N, 0.0, 0.6
        for c in contacts:
            if c - 2.0 <= t < c:
                dist, speed = 0.05 * (c - t), 0.05
        for d, v in WRISTS:
            values[d], values[v] = 0.9, 0.0
        values[WRISTS[0][0]], values[WRISTS[0][1]] = dist, speed
        flags = ["poor_visibility"] if poor_after is not None and t > poor_after else []
        return [{"object_id": 3, "person_ids": list(people), "object_class": "backpack", "values": values,
                 "mask": [True] * N, "data_quality": flags, "history_count": 30, "ready": True}]
    return cands


@pytest.fixture(scope="module")
def pipeline(tmp_path_factory):
    root = tmp_path_factory.mktemp("final")
    manifest = write_dataset(root / "data", [
        {"vid": "S1_R1", "split": "train",
         "annotations": [pickup("S1_R1", 6.0, 6.8), pickup("S1_R1", 14.0, 14.8)],
         "features": {"candidates": approach([6.0, 14.0])}},
        {"vid": "S4_R1", "split": "train", "annotations": [handover("S4_R1", 9.0, 10.0, 10.6)],
         "features": {"candidates": approach([10.0], people=(1, 2))}},
        {"vid": "S2_R1", "split": "val",
         "annotations": [pickup("S2_R1", 8.0, 8.8), pickup("S2_R1", 15.0, 15.8)],
         "features": {"candidates": approach([8.0, 15.0])}},
        {"vid": "S3_R1", "split": "test",
         "annotations": [pickup("S3_R1", 7.0, 7.8), pickup("S3_R1", 16.0, 16.8, visibility="partial_occlusion")],
         "features": {"candidates": approach([7.0, 16.0], poor_after=17.0)}},
        {"vid": "C1_R1", "split": "continuous", "features": {"candidates": approach([])}},
    ])
    data_cfg = root / "aa.json"
    data_cfg.write_text(json.dumps({"manifest": str(manifest), "cache_dir": str(root / "cache"),
                                    "horizons_s": [0.5, 1.0, 2.0], "primary_horizon_s": 1.0}))
    assert aa_build.main(["--config", str(data_cfg)]) == 0

    bench_cfg = root / "bench.json"
    bench_cfg.write_text(json.dumps({"data_config": str(data_cfg), "output_dir": str(root / "bench"),
                                     "models": ["distance_velocity", "logistic_regression"],
                                     "grouping_window_s": 1.0, "system_latency_s": 0.0,
                                     "max_distance_grid": [0.1], "threshold_quantiles": 11}))
    assert aa_benchmark.main(["--config", str(bench_cfg)]) == 0
    (bench_run,) = list((root / "bench").iterdir())

    gru_cfg = json.loads(open("config/aa_gru.example.json", encoding="utf-8").read())
    gru_cfg.update({"data_config": str(data_cfg), "output_dir": str(root / "runs"), "epochs": 30,
                    "patience": 10, "hidden_size_grid": [16], "num_layers_grid": [1],
                    "learning_rate": 0.005, "max_distance_grid": [0.1]})
    (root / "gru.json").write_text(json.dumps(gru_cfg))
    assert aa_gru.main(["--config", str(root / "gru.json")]) == 0
    (gru_run,) = list((root / "runs").iterdir())
    shutil.copytree(gru_run / "artifact", root / "models" / "action-gru-v1")
    manifest = json.loads((root / "models/action-gru-v1/manifest.json").read_text())
    assert manifest['purpose'] == 'test_fixture'

    (root / "latency.jsonl").write_text("\n".join(
        json.dumps({"request_id": f"r{i}", "system_latency_ms": ms}) for i, ms in enumerate([100, 200, 300])))
    controls = [{"scenario": "corrupt video", "expected": "failed with reason", "observed": "failed: decode error",
                 "passed": True, "evidence": "manual"}]
    (root / "controls.json").write_text(json.dumps(controls))
    final_cfg = root / "final.json"
    final_cfg.write_text(json.dumps({
        "data_config": str(data_cfg), "model_root": str(root / "models"), "model_id": "action-gru-v1",
        "baseline_results": str(bench_run / "results.json"),
        "baseline_models": ["distance_velocity", "logistic_regression"], "primary_horizon_s": 1.0,
        "grouping_window_s": 1.0, "latency_records": str(root / "latency.jsonl"),
        "control_results": str(root / "controls.json"), "output_dir": str(root / "final")}))
    return root, final_cfg


def results(root):
    (out,) = list((root / "final").iterdir())
    return out, json.loads((out / "results.json").read_text(encoding="utf-8"))


def test_final_report_covers_actions_horizons_models_latency_and_checks(pipeline):
    root, cfg = pipeline
    from src.vision.anticipation_artifact import read_artifact as production_reader
    with pytest.raises(ArtifactError, match='Test-fixture'):
        production_reader(root / 'models', 'action-gru-v1')
    assert aa_final.main(["--config", str(cfg)]) == 0
    out, r = results(root)
    assert (out / "report.md").is_file()
    assert set(r["horizons"]) == {"0.5", "1", "2"}
    for models in r["horizons"].values():
        assert set(models) == {"gru", "distance_velocity", "logistic_regression"}
        for m in models.values():
            assert {"pickup", "handover", "all"} <= set(m["test"])
            assert m["continuous"] is not None
    assert r["latency"]["median_ms"] == 200 and r["latency"]["count"] == 3
    t = r["horizons"]["1"]["gru"]["test"]["pickup"]
    if t["mean_video_lead_time_s"] is not None:
        assert t["mean_effective_lead_time_s"] == pytest.approx(t["mean_video_lead_time_s"] - 0.2)
    names = {c["check"]: c["passed"] for c in r["checks"]}
    assert all(names.values()), r["checks"]
    assert "future_change_does_not_change_past_forecasts" in names
    rob = r["robustness"]
    assert rob["quality_flag_rows"]["poor_visibility"] > 0
    assert set(rob["gru_primary_recall_by_visibility"]) == {"clear", "partial_occlusion"}
    assert r["controls"][0]["passed"] and len(r["test_manifest"]) == 2
    assert all(row["features_sha256"] for row in r["test_manifest"])


def test_rerun_needs_a_reason_and_must_reproduce(pipeline):
    root, cfg = pipeline
    if not (root / "final").exists():
        assert aa_final.main(["--config", str(cfg)]) == 0
    assert aa_final.main(["--config", str(cfg)]) == 1  # no silent re-evaluation of the final test
    assert aa_final.main(["--config", str(cfg), "--rerun-reason", "reproduction by Aldiyar"]) == 0
    out, r = results(root)
    assert r["reruns"][-1] == {"reason": "reproduction by Aldiyar", "identical_metrics": True}
    assert len((out / "runs.log").read_text().splitlines()) >= 2


def test_tampered_normalization_fails_the_audit(pipeline, tmp_path):
    root, cfg = pipeline
    models = tmp_path / "models"
    shutil.copytree(root / "models", models)
    manifest_path = models / "action-gru-v1" / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["normalization"]["mean"][0] += 1.0  # e.g. statistics refit on all data
    manifest_path.write_text(json.dumps(manifest))
    bad = json.loads(cfg.read_text())
    bad.update({"model_root": str(models), "output_dir": str(tmp_path / "out")})
    bad_cfg = tmp_path / "final.json"
    bad_cfg.write_text(json.dumps(bad))
    assert aa_final.main(["--config", str(bad_cfg)]) == 1
    (out,) = list((tmp_path / "out").iterdir())
    r = json.loads((out / "results.json").read_text())
    assert {c["check"]: c["passed"] for c in r["checks"]}["normalization_train_only"] is False
