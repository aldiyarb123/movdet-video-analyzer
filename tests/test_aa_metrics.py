"""DIP-54: event matching, deduplication, false alerts per hour and lead time."""

import pytest

from src.evaluation.aa_metrics import Alert, TargetEvent, event_metrics, group_alerts, window_metrics


def alert(t, people=(1,), action="pickup", obj=3, video="V1"):
    return Alert(video, obj, tuple(people), action, t)


def pickup_event(t, confirmed=True):
    return TargetEvent("V1", "pickup", 3, frozenset({1}), None, t, confirmed)


def handover_event(t, receiver=2):
    return TargetEvent("V1", "handover", 3, frozenset({1, 2}), receiver, t, True)


def test_repeated_alerts_are_grouped():
    groups = group_alerts([alert(1.0), alert(1.1), alert(1.2), alert(5.0)], grouping_window_s=1.0)
    assert [g.times for g in groups] == [[1.0, 1.1, 1.2], [5.0]]


def test_alert_within_horizon_matches_and_lead_time_is_on_video_timeline():
    m = event_metrics([alert(9.2), alert(9.3)], [pickup_event(10.0)], 1.0, 1.0,
                      footage_hours=1.0, system_latency_s=0.3)
    assert m["pickup"]["true_positive"] == 1 and m["pickup"]["false_alerts"] == 0
    assert m["pickup"]["median_video_lead_time_s"] == pytest.approx(0.8)
    assert m["pickup"]["mean_effective_lead_time_s"] == pytest.approx(0.5)


@pytest.mark.parametrize("t", [8.5, 10.0, 10.5])  # too early for H=1 s, at contact, after contact
def test_alert_outside_horizon_does_not_match(t):
    m = event_metrics([alert(t)], [pickup_event(10.0)], 1.0, 1.0, footage_hours=1.0)
    assert m["pickup"]["true_positive"] == 0
    assert m["pickup"]["false_alerts"] == 1 and m["pickup"]["false_negative"] == 1


def test_handover_needs_the_receiver_in_the_candidate():
    wrong = event_metrics([alert(9.5, people=(1, 5), action="handover")], [handover_event(10.0)],
                          1.0, 1.0, 1.0)
    right = event_metrics([alert(9.5, people=(1, 2), action="handover")], [handover_event(10.0)],
                          1.0, 1.0, 1.0)
    assert wrong["handover"]["true_positive"] == 0
    assert right["handover"]["true_positive"] == 1


def test_event_counts_once_and_extra_groups_are_false_alerts():
    m = event_metrics([alert(9.0), alert(9.8, people=(1, 4))], [pickup_event(10.0)], 1.0, 0.2, 1.0)
    assert m["pickup"]["true_positive"] == 1
    # the second candidate (1, 4) also contains person 1 but the event is already counted
    assert m["pickup"]["false_alerts"] == 1


def test_unconfirmed_event_is_not_required_and_not_a_false_alert():
    m = event_metrics([alert(9.5)], [pickup_event(10.0, confirmed=False)], 1.0, 1.0, 1.0)
    assert m["pickup"]["events"] == 0 and m["pickup"]["false_alerts"] == 0


def test_false_alerts_per_hour():
    m = event_metrics([alert(1.0), alert(100.0), alert(200.0)], [], 1.0, 1.0, footage_hours=0.5)
    assert m["all"]["false_alerts_per_hour"] == pytest.approx(6.0)


def test_window_metrics_per_action():
    m = window_metrics(["pickup", "none", "handover", "pickup"], ["pickup", "pickup", "none", "none"])
    assert m["pickup"]["precision"] == 0.5 and m["pickup"]["recall"] == 0.5
    assert m["handover"]["recall"] == 0.0
