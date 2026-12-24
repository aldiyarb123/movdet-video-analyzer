"""Event-level anticipation metrics shared by every model (DIP-54, later DIP-57/DIP-63).

Rules follow docs/action-anticipation/evaluation-protocol.md (DIP-47):

* A forecast issued at ``t`` with horizon ``H`` is correct for an event whose
  target time lies in ``(t, t + H]`` with the same video, action, object track
  and a consistent person track (pickup: the participant; handover: the receiver).
* Alert deduplication: consecutive alerts of the same video, object, people and
  action whose gaps are at most ``grouping_window_s`` form one alert group.
  A group matches at most one event; an event is counted at most once.
* Video lead time = target time - first matching alert of the group. System
  latency is never subtracted from it; ``effective lead time`` subtracts a
  configured, measured latency and is reported separately.
* Unconfirmed (ambiguous / review) events are neither required (no FN) nor
  allowed to create false alerts.
"""

from __future__ import annotations

from dataclasses import dataclass
from statistics import mean, median

POSITIVE_ACTIONS = ("pickup", "handover")


@dataclass(frozen=True)
class Alert:
    source_video_id: str
    object_id: int
    person_ids: tuple[int, ...]
    action: str
    issue_time_s: float


@dataclass(frozen=True)
class TargetEvent:
    source_video_id: str
    action: str
    object_id: int
    person_ids: frozenset[int]
    receiver_id: int | None
    target_time_s: float
    confirmed: bool


@dataclass
class AlertGroup:
    key: tuple
    times: list[float]

    @property
    def first(self) -> float:
        return self.times[0]


def group_alerts(alerts: list[Alert], grouping_window_s: float) -> list[AlertGroup]:
    by_key: dict[tuple, list[float]] = {}
    for a in alerts:
        by_key.setdefault((a.source_video_id, a.object_id, a.person_ids, a.action), []).append(
            a.issue_time_s
        )
    groups: list[AlertGroup] = []
    for key, times in sorted(by_key.items()):
        times.sort()
        current = [times[0]]
        for t in times[1:]:
            if t - current[-1] <= grouping_window_s + 1e-9:
                current.append(t)
            else:
                groups.append(AlertGroup(key, current))
                current = [t]
        groups.append(AlertGroup(key, current))
    return groups


def _consistent(group: AlertGroup, ev: TargetEvent) -> bool:
    video, obj, people, action = group.key
    if (video, obj, action) != (ev.source_video_id, ev.object_id, ev.action):
        return False
    if ev.action == "handover":
        return ev.receiver_id in people
    return bool(ev.person_ids & set(people))


def _issue_time(group: AlertGroup, ev: TargetEvent, horizon_s: float) -> float | None:
    valid = [t for t in group.times if t < ev.target_time_s <= t + horizon_s + 1e-9]
    return valid[0] if valid else None


def _ratio(a: float, b: float) -> float:
    return a / b if b else 0.0


def match_events(alerts, events, horizon_s, grouping_window_s):
    """Shared assignments for metrics and case-level diagnostics."""
    groups = group_alerts(alerts, grouping_window_s)
    used: set[int] = set()
    matched: list[tuple[TargetEvent, float]] = []
    missed: list[TargetEvent] = []

    for ev in sorted(events, key=lambda e: e.target_time_s):
        best = None
        for gi, g in enumerate(groups):
            if gi in used or not _consistent(g, ev):
                continue
            t = _issue_time(g, ev, horizon_s)
            if t is not None and (best is None or t < best[1]):
                best = (gi, t)
        if best is not None:
            used.add(best[0])
            if ev.confirmed:
                matched.append((ev, ev.target_time_s - best[1]))

        elif ev.confirmed:
            missed.append(ev)

    false_groups = [
        g for gi, g in enumerate(groups) if gi not in used
    ]
    return groups, matched, missed, false_groups


def event_metrics(
    alerts: list[Alert],
    events: list[TargetEvent],
    horizon_s: float,
    grouping_window_s: float,
    footage_hours: float,
    system_latency_s: float = 0.0,
) -> dict:
    groups, matched, missed, false_groups = match_events(alerts, events, horizon_s, grouping_window_s)
    required = [ev for ev in events if ev.confirmed]
    result: dict = {"alert_groups": len(groups)}
    for action in (*POSITIVE_ACTIONS, "all"):
        req = [e for e in required if action == "all" or e.action == action]
        tp = [m for m in matched if action == "all" or m[0].action == action]
        fp = [g for g in false_groups if action == "all" or g.key[3] == action]
        # None (not 0) when there is nothing to measure, so empty classes are not reported as failures
        precision = _ratio(len(tp), len(tp) + len(fp)) if tp or fp else None
        recall = _ratio(len(tp), len(req)) if req else None
        f1 = (_ratio(2 * precision * recall, precision + recall)
              if precision is not None and recall is not None else None)
        leads = [lead for _, lead in tp]
        result[action] = {
            "events": len(req),
            "true_positive": len(tp),
            "false_negative": sum(action == "all" or ev.action == action for ev in missed),
            "false_alerts": len(fp),
            "event_recall": recall,
            "precision": precision,
            "f1": f1,
            "false_alerts_per_hour": _ratio(len(fp), footage_hours),
            "mean_video_lead_time_s": mean(leads) if leads else None,
            "median_video_lead_time_s": median(leads) if leads else None,
            "mean_effective_lead_time_s": mean(leads) - system_latency_s if leads else None,
        }
    return result


def window_metrics(y_true: list[str], y_pred: list[str]) -> dict:
    """Per-action precision/recall/F1 over windows (labels: pickup, handover, none)."""

    out = {}
    for action in POSITIVE_ACTIONS:
        tp = sum(t == action and p == action for t, p in zip(y_true, y_pred))
        fp = sum(t != action and p == action for t, p in zip(y_true, y_pred))
        fn = sum(t == action and p != action for t, p in zip(y_true, y_pred))
        precision, recall = _ratio(tp, tp + fp), _ratio(tp, tp + fn)
        out[action] = {
            "support": tp + fn,
            "precision": precision,
            "recall": recall,
            "f1": _ratio(2 * precision * recall, precision + recall),
        }
    return out
