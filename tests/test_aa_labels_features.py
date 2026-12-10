"""DIP-53 criterion 1 (annotations) and feature-cache checks."""

import json

import pytest

from aa_helpers import (cancelled, handover, pickup, schema_record, write_dataset,
                        write_features)
from src.data.aa_features import FeatureCacheError, read_feature_cache
from src.data.aa_labels import load_dataset


def test_valid_annotations_load(tmp_path):
    manifest = write_dataset(tmp_path, [
        {"vid": "S1_R1", "split": "train",
         "annotations": [pickup("S1_R1", 5.0, 5.8), handover("S1_R1", 9.0, 10.0, 10.6),
                         cancelled("S1_R1")]},
    ])
    recordings, report = load_dataset(manifest)
    assert report.ok, report.errors
    events = recordings[0].events
    assert [e.action for e in events] == ["pickup", "handover", "no_event"]
    assert events[1].target_time == 10.0  # receiver's first contact, not the giver's
    assert events[1].receiver_track == 2


def test_schema_violations_are_reported(tmp_path):
    bad = pickup("S1_R1", 5.0, 5.8)
    del bad["visibility"]
    manifest = write_dataset(tmp_path, [{"vid": "S1_R1", "split": "train", "annotations": [bad]}])
    recordings, report = load_dataset(manifest)
    assert recordings == []
    assert any("visibility" in e for e in report.errors)


def test_time_order_and_ids_are_checked(tmp_path):
    manifest = write_dataset(tmp_path, [
        {"vid": "S1_R1", "split": "train",
         "annotations": [handover("S1_R1", 9.0, 11.0, 10.6),  # receiver contact after completion
                         pickup("S1_R1", 6.0, 5.0),  # contact after completion
                         pickup("S1_R1", 1.0, 2.0, object_id="object_99")]},  # no tracker link
    ])
    _, report = load_dataset(manifest)
    text = "\n".join(report.errors)
    assert "receiver_contact_time <= completion_time" in text
    assert "contact_time must be <= completion_time" in text
    assert "no track_ids entry for ['object_99']" in text


def test_session_cannot_be_in_two_splits(tmp_path):
    manifest = write_dataset(tmp_path, [
        {"vid": "S1_R1", "split": "train"},
        {"vid": "S1_R2", "split": "test"},
    ])
    _, report = load_dataset(manifest)
    assert any("is in both" in e for e in report.errors)


def test_ambiguous_annotations_are_kept_and_listed(tmp_path):
    manifest = write_dataset(tmp_path, [
        {"vid": "S1_R1", "split": "train",
         "annotations": [pickup("S1_R1", 5.0, 5.8, annotation_status="ambiguous")]},
    ])
    recordings, report = load_dataset(manifest)
    assert report.ok and len(recordings[0].events) == 1
    assert report.ambiguous == ["S1_R1#0"]


def test_complete_cache_is_accepted(tmp_path):
    cache = read_feature_cache(write_features(tmp_path / "f.jsonl", "S1_R1"), "S1_R1")
    assert cache.steps == 30 and len(cache.frames) == 200


@pytest.mark.parametrize("kwargs, message", [
    ({"complete": False}, "partial cache"),
    ({"schema": schema_record(schema_version="interaction-v0")}, "schema_version"),
    ({"schema": schema_record(feature_names=["a", "b"])}, "feature names/order"),
])
def test_bad_caches_are_rejected(tmp_path, kwargs, message):
    path = write_features(tmp_path / "f.jsonl", "S1_R1", **kwargs)
    with pytest.raises(FeatureCacheError, match=message):
        read_feature_cache(path, "S1_R1")


def test_cache_of_another_recording_is_rejected(tmp_path):
    path = write_features(tmp_path / "f.jsonl", "OTHER")
    with pytest.raises(FeatureCacheError, match="belongs to"):
        read_feature_cache(path, "S1_R1")


def test_time_must_increase(tmp_path):
    path = write_features(tmp_path / "f.jsonl", "S1_R1", seconds=1.0)
    lines = path.read_text(encoding="utf-8").splitlines()
    frame = json.loads(lines[3])
    frame["timestamp_s"] = 0.0
    lines[3] = json.dumps(frame)
    path.write_text("\n".join(lines), encoding="utf-8")
    with pytest.raises(FeatureCacheError, match="must increase"):
        read_feature_cache(path, "S1_R1")
