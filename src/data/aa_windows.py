"""Build past-only training windows from DIP-52 feature rows (DIP-53).

For every candidate (one object + one or two people) and every sampled row
where DIP-52 marked the history ``ready``, the window is the last ``steps``
rows of that candidate, ending at issue time ``t``. For each horizon H the
label is the nearest confirmed or unconfirmed positive event of the same
object and person whose target time lies in ``(t, t + H]``:

* pickup target: ``contact_time``;
* handover target: the receiver's first contact (``receiver_contact_time``);
  the receiver must be one of the candidate's people.

Otherwise the label is ``"none"``.

Leakage rules (criterion 4):
* the window ends strictly before the target it predicts;
* inputs are DIP-52 current-frame features only: no whole-track statistics,
  final ``moving`` labels, future frames, giver/receiver roles or IDs;
* future annotations decide the label only, never the input;
* if ``t + H`` is after the last observed sample, the future is unknown and
  the label is ``None`` (no false ``"none"``);
* windows inside a started positive action (target <= t <= completion) are skipped.

Rows that are not ``ready`` are *insufficient data*, a state distinct from
*no event*; they produce no window and are counted.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

import numpy as np

from src.data.aa_features import FeatureCache
from src.data.aa_labels import Event, Recording

NONE = "none"


@dataclass(frozen=True)
class Window:
    source_video_id: str
    session_id: str
    split: str
    source: str
    object_id: int
    person_ids: tuple[int, ...]
    object_class: str
    frame_id: int
    issue_time_s: float
    values: np.ndarray  # (steps, F) float32
    mask: np.ndarray  # (steps, F) bool
    labels: dict[str, str | None]  # "1" -> "pickup" | "handover" | "none" | None
    ambiguous: bool
    negative_tags: tuple[str, ...]


@dataclass
class WindowSummary:
    insufficient_data: int = 0
    in_progress_skipped: int = 0


def horizon_key(h: float) -> str:
    return f"{h:g}"


def _matches(ev: Event, object_id: int, people: frozenset[int]) -> bool:
    if ev.object_track != object_id:
        return False
    if ev.action == "handover":
        return ev.receiver_track in people
    return bool(ev.person_tracks & people)


def build_windows(
    rec: Recording, cache: FeatureCache, horizons_s: tuple[float, ...], summary: WindowSummary
) -> list[Window]:
    steps = cache.steps
    max_span = cache.history_s + 1.5 / cache.sample_hz
    last_t = cache.last_timestamp
    rows: dict[tuple[int, tuple[int, ...]], list[tuple[dict, dict]]] = defaultdict(list)
    windows: list[Window] = []

    for frame in cache.frames:
        for cand in frame.get("candidates", []):
            key = (int(cand["object_id"]), tuple(int(p) for p in cand["person_ids"]))
            history = rows[key]
            history.append((frame, cand))
            if not cand.get("ready", False) or len(history) < steps:
                summary.insufficient_data += 1
                continue
            past = history[-steps:]
            t = float(frame["timestamp_s"])
            if t - float(past[0][0]["timestamp_s"]) > max_span:
                summary.insufficient_data += 1
                continue

            people = frozenset(key[1])
            related = [ev for ev in rec.events if _matches(ev, key[0], people)]
            positives = sorted(
                (ev for ev in related if ev.positive and ev.target_time is not None),
                key=lambda ev: ev.target_time,
            )
            if any(ev.target_time <= t <= ev.completion_time for ev in positives):
                summary.in_progress_skipped += 1
                continue

            labels: dict[str, str | None] = {}
            ambiguous = False
            for h in horizons_s:
                nearest = next((ev for ev in positives if t < ev.target_time <= t + h), None)
                if nearest is not None:
                    labels[horizon_key(h)] = nearest.action
                    ambiguous |= not nearest.confirmed
                elif t + h > last_t:
                    labels[horizon_key(h)] = None
                else:
                    labels[horizon_key(h)] = NONE
            if all(v is None for v in labels.values()):
                continue
            negative_tags = tuple(
                sorted({ev.outcome for ev in related if ev.action == "no_event"})
            )
            ambiguous |= any(not ev.confirmed for ev in related if ev.action == "no_event")

            windows.append(
                Window(
                    source_video_id=rec.source_video_id,
                    session_id=rec.session_id,
                    split=rec.split,
                    source=rec.source,
                    object_id=key[0],
                    person_ids=key[1],
                    object_class=str(cand.get("object_class", "")),
                    frame_id=int(frame["frame_id"]),
                    issue_time_s=t,
                    values=np.asarray([c["values"] for _, c in past], dtype=np.float32),
                    mask=np.asarray([c["mask"] for _, c in past], dtype=bool),
                    labels=labels,
                    ambiguous=ambiguous,
                    negative_tags=negative_tags,
                )
            )
    return windows


def window_stats(windows: list[Window], horizons_s: tuple[float, ...], summary: WindowSummary) -> dict:
    stats: dict = {
        "insufficient_data_rows": summary.insufficient_data,
        "in_progress_skipped": summary.in_progress_skipped,
        "splits": {},
    }
    for w in windows:
        s = stats["splits"].setdefault(
            w.split,
            {
                "windows": 0,
                "recordings": set(),
                "ambiguous": 0,
                "negative_tags": {},
                "labels": {horizon_key(h): {} for h in horizons_s},
            },
        )
        s["windows"] += 1
        s["recordings"].add(w.source_video_id)
        s["ambiguous"] += int(w.ambiguous)
        for tag in w.negative_tags:
            s["negative_tags"][tag] = s["negative_tags"].get(tag, 0) + 1
        for k, label in w.labels.items():
            name = "unobserved_future" if label is None else label
            s["labels"][k][name] = s["labels"][k].get(name, 0) + 1
    for s in stats["splits"].values():
        s["recordings"] = len(s["recordings"])
    return stats
