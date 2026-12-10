"""DIP-54 end to end: DIP-53 cache -> tuned on validation -> report + continuous false alerts."""

import json

from aa_helpers import N, pickup, write_dataset
from src.data import aa_build
from src.evaluation import aa_benchmark
from src.evaluation.aa_baseline import WRISTS


def approach(contacts):
    """Wrist 0 of person 1 closes in on object 3 during the 2 s before each contact time."""

    def cands(i, t):
        values, speed, dist = [0.5] * N, 0.0, 0.6
        for c in contacts:
            if c - 2.0 <= t < c:
                dist, speed = 0.05 * (c - t), 0.05
        for d, v in WRISTS:
            values[d], values[v] = 0.9, 0.0
        values[WRISTS[0][0]], values[WRISTS[0][1]] = dist, speed
        return [{"object_id": 3, "person_ids": [1], "object_class": "backpack", "values": values,
                 "mask": [True] * N, "data_quality": [], "history_count": 30, "ready": True}]
    return cands


def configs(tmp_path, test_contacts=(12.0,)):
    manifest = write_dataset(tmp_path / "data", [
        {"vid": "S1_R1", "split": "train", "annotations": [pickup("S1_R1", 10.0, 10.8)],
         "features": {"candidates": approach([10.0])}},
        {"vid": "S2_R1", "split": "val",
         "annotations": [pickup("S2_R1", 8.0, 8.8), pickup("S2_R1", 15.0, 15.8)],
         "features": {"candidates": approach([8.0, 15.0])}},
        {"vid": "S3_R1", "split": "test",
         "annotations": [pickup("S3_R1", c, c + 0.8) for c in test_contacts],
         "features": {"candidates": approach(list(test_contacts))}},
        {"vid": "C1_R1", "split": "continuous", "features": {"candidates": approach([])}},
    ])
    data_cfg = tmp_path / "aa.json"
    data_cfg.write_text(json.dumps({"manifest": str(manifest), "cache_dir": str(tmp_path / "cache"),
                                    "horizons_s": [0.5, 1.0, 2.0], "primary_horizon_s": 1.0}))
    bench_cfg = tmp_path / "bench.json"
    bench_cfg.write_text(json.dumps({
        "data_config": str(data_cfg), "output_dir": str(tmp_path / "bench"),
        "models": ["distance_velocity", "logistic_regression"], "grouping_window_s": 1.0,
        "system_latency_s": 0.2, "max_distance_grid": [0.05, 0.1, 0.2], "threshold_quantiles": 21}))
    assert aa_build.main(["--config", str(data_cfg)]) == 0
    return bench_cfg


def results(tmp_path):
    (out,) = list((tmp_path / "bench").iterdir())
    return out, json.loads((out / "results.json").read_text(encoding="utf-8"))


def test_benchmark_reports_actions_horizons_continuous_and_versions(tmp_path):
    cfg = configs(tmp_path)
    assert aa_benchmark.main(["--config", str(cfg)]) == 0
    out, r = results(tmp_path)
    assert (out / "report.md").is_file()
    assert set(r["horizons"]) == {"0.5", "1", "2"}
    dv = r["horizons"]["1"]["distance_velocity"]
    assert dv["report"]["events"]["pickup"]["event_recall"] == 1.0  # validation report
    assert dv["continuous"]["events"]["all"]["false_alerts_per_hour"] == 0.0
    lead = dv["report"]["events"]["pickup"]
    assert lead["mean_effective_lead_time_s"] == lead["mean_video_lead_time_s"] - 0.2
    assert r["data"]["feature_schema"]["schema_version"] == "interaction-v1"
    assert r["matching_rules"] and len(r["reproduce"]) == 2


def test_test_split_does_not_influence_tuning(tmp_path):
    a = configs(tmp_path / "a", test_contacts=(12.0,))
    b = configs(tmp_path / "b", test_contacts=(5.0, 12.0, 17.0))
    assert aa_benchmark.main(["--config", str(a), "--report", "test"]) == 0
    assert aa_benchmark.main(["--config", str(b), "--report", "test"]) == 0
    _, ra = results(tmp_path / "a")
    _, rb = results(tmp_path / "b")
    for h in ra["horizons"]:
        for name in ra["horizons"][h]:
            assert ra["horizons"][h][name]["threshold"] == rb["horizons"][h][name]["threshold"]


def test_benchmark_is_reproducible(tmp_path):
    cfg = configs(tmp_path)
    assert aa_benchmark.main(["--config", str(cfg)]) == 0
    _, first = results(tmp_path)
    assert aa_benchmark.main(["--config", str(cfg)]) == 0
    _, second = results(tmp_path)
    first.pop("git_commit"), second.pop("git_commit")
    assert first == second


def test_missing_cache_is_reported(tmp_path):
    cfg = tmp_path / "bench.json"
    data = tmp_path / "aa.json"
    data.write_text(json.dumps({"manifest": "x.csv", "cache_dir": str(tmp_path / "none"),
                                "horizons_s": [1.0]}))
    cfg.write_text(json.dumps({"data_config": str(data), "output_dir": str(tmp_path / "o")}))
    assert aa_benchmark.main(["--config", str(cfg)]) == 1
