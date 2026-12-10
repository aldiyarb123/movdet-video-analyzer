"""DIP-53 criteria 4 and 5: past-only windows, honest labels, negatives."""

import numpy as np

from aa_helpers import candidate, cancelled, handover, pickup, write_dataset
from src.data.aa_features import read_feature_cache
from src.data.aa_labels import load_dataset
from src.data.aa_windows import NONE, WindowSummary, build_windows, window_stats

H = (0.5, 1.0, 2.0)


def windows_for(tmp_path, annotations, features=None):
    manifest = write_dataset(tmp_path, [{"vid": "S1_R1", "split": "train",
                                         "annotations": annotations, "features": features or {}}])
    recordings, report = load_dataset(manifest)
    assert report.ok, report.errors
    rec = recordings[0]
    summary = WindowSummary()
    cache = read_feature_cache(rec.features_path, rec.source_video_id)
    return build_windows(rec, cache, H, summary), summary, cache


def test_windows_need_a_full_ready_history(tmp_path):
    def cands(i, t):
        return [candidate(3, [1], ready=i >= 40)]

    windows, summary, _ = windows_for(tmp_path, [], {"candidates": cands})
    assert min(w.issue_time_s for w in windows) == 4.0
    assert summary.insufficient_data == 40  # insufficient data is not "none"
    assert all(w.values.shape == (30, len(w.values[0])) for w in windows)


def test_positive_window_ends_before_contact(tmp_path):
    windows, _, _ = windows_for(tmp_path, [pickup("S1_R1", 10.0, 10.8)])
    for w in windows:
        for k, label in w.labels.items():
            if label == "pickup":
                assert w.issue_time_s < 10.0 <= w.issue_time_s + float(k)
    one_second = sorted(round(w.issue_time_s, 1) for w in windows if w.labels["1"] == "pickup")
    assert one_second == [round(9.0 + i / 10, 1) for i in range(10)]  # 9.0 .. 9.9


def test_inside_started_action_is_skipped(tmp_path):
    windows, summary, _ = windows_for(tmp_path, [pickup("S1_R1", 10.0, 10.8)])
    assert not any(10.0 <= w.issue_time_s <= 10.8 for w in windows)
    assert summary.in_progress_skipped == 9  # 10.0 .. 10.8


def test_handover_target_is_receiver_contact_for_receiver_candidates(tmp_path):
    def cands(i, t):
        return [candidate(3, [1]), candidate(3, [1, 2])]

    windows, _, _ = windows_for(tmp_path, [handover("S1_R1", 9.0, 12.0, 12.5)], {"candidates": cands})
    pair = [w for w in windows if w.person_ids == (1, 2)]
    giver_only = [w for w in windows if w.person_ids == (1,)]
    assert sorted(round(w.issue_time_s, 1) for w in pair if w.labels["0.5"] == "handover") == [
        11.5, 11.6, 11.7, 11.8, 11.9]
    assert all(set(w.labels.values()) <= {NONE, None} for w in giver_only)


def test_no_false_none_without_observed_future(tmp_path):
    windows, _, cache = windows_for(tmp_path, [])
    last = cache.last_timestamp
    for w in windows:
        for k, label in w.labels.items():
            assert (label is None) == (w.issue_time_s + float(k) > last)


def test_cancelled_actions_are_tagged_negatives(tmp_path):
    windows, _, _ = windows_for(tmp_path, [cancelled("S1_R1")])
    assert windows and all(w.negative_tags == ("cancelled",) for w in windows)
    stats = window_stats(windows, H, WindowSummary())
    assert stats["splits"]["train"]["negative_tags"]["cancelled"] == len(windows)


def test_ambiguous_target_is_flagged(tmp_path):
    windows, _, _ = windows_for(
        tmp_path, [pickup("S1_R1", 10.0, 10.8, annotation_status="review_required")])
    assert any(w.ambiguous for w in windows if w.labels["1"] == "pickup")


def test_changing_the_future_does_not_change_past_inputs(tmp_path):
    """Replace every value after t=12 s; windows issued up to 12 s keep identical inputs."""

    def changed(i, t):
        return [candidate(3, [1], value=0.5 if t <= 12.0 else 99.0)]

    base, _, _ = windows_for(tmp_path / "a", [])
    other, _, _ = windows_for(tmp_path / "b", [], {"candidates": changed})
    for a, b in zip(base, other):
        if a.issue_time_s <= 12.0:
            assert np.array_equal(a.values, b.values) and np.array_equal(a.mask, b.mask)
