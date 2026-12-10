"""DIP-53 criteria 2, 3 and 5: shared extractor, versions, train-only normalisation, one command."""

import json

import numpy as np

from aa_helpers import candidate, pickup, schema_record, write_dataset
from src.data import aa_build


def config_file(tmp_path, manifest):
    path = tmp_path / "aa.json"
    path.write_text(json.dumps({"manifest": str(manifest), "cache_dir": str(tmp_path / "out"),
                                "horizons_s": [0.5, 1.0, 2.0], "primary_horizon_s": 1.0}),
                    encoding="utf-8")
    return path


def only_cache(tmp_path):
    (cache,) = list((tmp_path / "out").iterdir())
    return cache


def dataset(tmp_path, **test_features):
    return write_dataset(tmp_path, [
        {"vid": "S1_R1", "split": "train", "annotations": [pickup("S1_R1", 10.0, 10.8)],
         "features": {"candidates": lambda i, t: [candidate(3, [1], value=1.0, masked_value=500.0)]}},
        {"vid": "S2_R1", "split": "test",
         "features": test_features or {"candidates": lambda i, t: [candidate(3, [1], value=1000.0)]}},
        {"vid": "N1_R1", "split": "train", "source": "ntu", "modality": "skeleton3d"},
    ])


def test_one_command_builds_reproducible_cache(tmp_path):
    cfg = config_file(tmp_path, dataset(tmp_path))
    assert aa_build.main(["--config", str(cfg)]) == 0
    first = only_cache(tmp_path)
    assert aa_build.main(["--config", str(cfg)]) == 0
    assert only_cache(tmp_path) == first  # same config -> same folder

    stats = json.loads((first / "stats.json").read_text(encoding="utf-8"))
    assert stats["splits"]["train"]["labels"]["1"]["pickup"] == 10
    data = np.load(first / "windows_train.npz")
    assert data["values"].shape[1:] == (30, data["values"].shape[2])
    assert set(data["label_1s"]) <= {"pickup", "none", ""}


def test_meta_has_versions_split_and_train_only_masked_normalisation(tmp_path):
    assert aa_build.main(["--config", str(config_file(tmp_path, dataset(tmp_path)))]) == 0
    meta = json.loads((only_cache(tmp_path) / "meta.json").read_text(encoding="utf-8"))

    norm = meta["normalisation"]
    assert norm["mean"][0] == 1.0  # test split value 1000 is not used
    assert norm["valid_counts"][-1] == 0 and norm["mean"][-1] == 0.0  # masked 500 is ignored
    assert meta["feature_schema"]["pose_model"] == "yolo11n-pose.pt"
    assert meta["feature_schema"]["schema_version"] == "interaction-v1"
    assert meta["splits"] == {"S1_R1": "train", "S2_R1": "test", "N1_R1": "train"}
    assert meta["skipped_non_rgb"] == ["N1_R1"]  # 3D skeletons are not mixed in
    assert meta["git_commit"]


def test_caches_from_different_extractor_settings_are_not_mixed(tmp_path):
    other = schema_record(pose_model="yolo11s-pose.pt")
    manifest = dataset(tmp_path, schema=other)
    assert aa_build.main(["--config", str(config_file(tmp_path, manifest))]) == 1
    assert not (tmp_path / "out").exists()


def test_invalid_annotations_stop_the_build(tmp_path):
    manifest = write_dataset(tmp_path, [
        {"vid": "S1_R1", "split": "train", "annotations": [pickup("S1_R1", 11.0, 10.0)]}])
    assert aa_build.main(["--config", str(config_file(tmp_path, manifest))]) == 1
    assert not (tmp_path / "out").exists()


def test_partial_feature_cache_stops_the_build(tmp_path):
    manifest = write_dataset(tmp_path, [
        {"vid": "S1_R1", "split": "train", "features": {"complete": False}}])
    assert aa_build.main(["--config", str(config_file(tmp_path, manifest))]) == 1
