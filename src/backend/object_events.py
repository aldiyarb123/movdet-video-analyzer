"""DIP-68: one normalized object-event model from annotations, alerts and detected contacts.

Sources and what they mean:
- ``annotation``: a human label (DIP-47/DIP-50 label file stored per job). Ground truth only when
  ``review_state == "confirmed"``.
- ``alert``: a DIP-60 model forecast. Never an observed event: ``contact_s`` is null and the
  predicted window is reported separately, together with the model score and the review state.
- ``contact``: a touch detected from the job's DIP-52 features by an explainable wrist-distance rule.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Iterable, Literal

from pydantic import BaseModel, ConfigDict, Field

from src.data.aa_labels import ValidationReport, parse_label_file
from src.vision.interaction_features import FEATURE_NAMES, SCHEMA_VERSION

Kind = Literal["touch", "pickup", "handover"]
Source = Literal["annotation", "alert", "contact"]
ObjectClass = Literal["laptop", "backpack", "suitcase"]
KINDS: tuple[str, ...] = ("touch", "pickup", "handover")
SOURCES: tuple[str, ...] = ("annotation", "alert", "contact")
ANNOTATIONS_FILE = "annotations.json"
MAX_ANNOTATION_BYTES = 2 * 1024 * 1024
WRIST_DISTANCE = (FEATURE_NAMES.index("person_a_left_wrist_distance"),
                  FEATURE_NAMES.index("person_a_right_wrist_distance"))

# Touch rule defaults (query parameters).
TOUCH_MAX_DISTANCE = 0.02   # wrist-to-object-box distance / image diagonal; 0 = inside the box
TOUCH_MIN_SAMPLES = 3       # K consecutive sampled frames (~0.3 s at 10 Hz)
TOUCH_MAX_GAP_SAMPLES = 2   # qualifying runs separated by <= 2 non-contact samples are merged


# ---- models --------------------------------------------------------------------------------
class EventObject(BaseModel):
    object_id: int = Field(description="Tracker ID of the object in this job")
    object_class: ObjectClass


class Participant(BaseModel):
    person_id: int = Field(description="Tracker ID of the person in this job")
    role: Literal["actor", "giver", "receiver"] | None = Field(
        None, description="actor for touch/pickup; giver/receiver for handover; null when unknown")


class PredictedWindow(BaseModel):
    from_s: float = Field(description="Source time of the forecast (first forecast of the alert)")
    to_s: float = Field(description="from_s + horizon_s: the event is predicted before this time")
    horizon_s: float


class ClipReference(BaseModel):
    state: str = Field(description="DIP-60 clip state: pending, encoding, ready, partial, failed, interrupted, missing")
    url: str | None = Field(description="GET URL of the evidence clip once ready/partial, otherwise null")


class ObjectEvent(BaseModel):
    model_config = ConfigDict(protected_namespaces=())
    event_id: str
    job_id: str
    kind: Kind
    source: Source
    review_state: str = Field(description="annotation: confirmed | ambiguous | review_required | review_pending; "
                                          "alert: unreviewed | confirmed | rejected | uncertain; contact: detected")
    object: EventObject
    participants: list[Participant]
    time_s: float = Field(description="Source time used by the interval rule: contact_s for annotations, "
                                      "start_s for touches, predicted_window.from_s for alerts")
    start_s: float | None = Field(description="annotation: first (giver) contact; touch: first contact sample")
    contact_s: float | None = Field(description="pickup: first contact; handover: receiver's first contact; "
                                                "touch: = start_s; always null for alerts (forecasts)")
    end_s: float | None = Field(description="annotation: completion time; touch: last contact sample")
    start_frame_id: int | None = None
    end_frame_id: int | None = None
    predicted_window: PredictedWindow | None = Field(None, description="alerts only")
    model_score: float | None = Field(None, description="alerts only; a softmax model score, NOT a probability")
    score_kind: Literal["softmax_score_not_verified_probability"] | None = None
    model_version: str | None = None
    alert_id: str | None = None
    clip: ClipReference | None = Field(None, description="alerts with recorded evidence; otherwise null")
    viewer_url: str = Field(description="UI route opening the job viewer at time_s")


class EventQuery(BaseModel):
    object_class: ObjectClass | None
    object_id: int | None
    start_s: float | None
    end_s: float | None
    kinds: list[Kind]
    sources: list[Source]
    include_unreviewed: bool
    touch_max_distance: float
    touch_min_samples: int
    touch_max_gap_samples: int


class EventCounts(BaseModel):
    by_kind: dict[str, int]
    by_source: dict[str, int]


class ObjectEventResponse(BaseModel):
    job_id: str
    query: EventQuery
    events: list[ObjectEvent]
    counts: EventCounts
    sources_available: dict[str, bool]
    notes: list[str]


# ---- annotations ---------------------------------------------------------------------------
class AnnotationError(ValueError):
    def __init__(self, errors):
        self.errors = list(errors)[:50]
        super().__init__("; ".join(self.errors))


def validate_label_file(data, job_track_ids: set[int]) -> dict:
    """Validate an exported DIP-50 label file for one job (reuses DIP-53 ``parse_label_file``).

    ``reviewed: false`` drafts are accepted for storage; their events are marked review_pending.
    """
    if not isinstance(data, dict):
        raise AnnotationError(["label file must be a JSON object"])
    report = ValidationReport()
    checked = {k: v for k, v in data.items() if k != "reviewed"}
    if parse_label_file(checked, report, "label file") is None or not report.ok:
        raise AnnotationError(report.errors or ["invalid label file"])
    if "reviewed" in data and not isinstance(data["reviewed"], bool):
        raise AnnotationError(["reviewed must be true or false"])
    unknown = sorted(name for name, tid in data["track_ids"].items() if tid not in job_track_ids)
    if unknown:
        raise AnnotationError([f"track_ids not found in this job's tracks: {', '.join(unknown)}"])
    return data


def save_annotations(job_dir: Path, data: dict) -> None:
    fd, tmp = tempfile.mkstemp(prefix=".annotations-", suffix=".tmp", dir=job_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, job_dir / ANNOTATIONS_FILE)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def annotation_events(job_id, data) -> list[ObjectEvent]:
    tracks = data["track_ids"]
    file_reviewed = data.get("reviewed", True) is not False
    events = []
    for index, ann in enumerate(data["annotations"]):
        if ann["action"] not in ("pickup", "handover") or ann["outcome"] == "cancelled":
            continue  # no_event / cancelled actions are not object events
        if not file_reviewed:
            state = "review_pending"
        elif ann["outcome"] == "ambiguous":
            state = "ambiguous"
        else:
            state = ann["annotation_status"]
        if ann["action"] == "handover":
            roles = {ann["giver_id"]: "giver", ann["receiver_id"]: "receiver"}
            contact = ann["receiver_contact_time"]
        else:
            roles = {pid: "actor" for pid in ann["participant_ids"]}
            contact = ann["contact_time"]
        participants = [Participant(person_id=tracks[pid], role=roles.get(pid)) for pid in ann["participant_ids"]]
        events.append(ObjectEvent(
            event_id=f"annotation-{index}", job_id=job_id, kind=ann["action"], source="annotation",
            review_state=state,
            object=EventObject(object_id=tracks[ann["object_id"]], object_class=ann["object_category"]),
            participants=sorted(participants, key=lambda p: (p.role != "giver", p.person_id)),
            time_s=contact, start_s=ann["contact_time"], contact_s=contact, end_s=ann["completion_time"],
            viewer_url=viewer_url(job_id, contact)))
    return events


# ---- alerts --------------------------------------------------------------------------------
def alert_events(job_id, alerts: Iterable[dict]) -> list[ObjectEvent]:
    events = []
    for alert in alerts:
        f = alert["forecast"]
        if f.get("action") not in ("pickup", "handover"):
            continue
        roles = "actor" if f["action"] == "pickup" and len(f["person_ids"]) == 1 else None
        clip = alert["clip"]
        events.append(ObjectEvent(
            event_id=f"alert-{alert['id']}", job_id=job_id, kind=f["action"], source="alert",
            review_state=alert["confirmation"]["status"],
            object=EventObject(object_id=f["object_id"], object_class=f["object_class"]),
            participants=[Participant(person_id=pid, role=roles) for pid in sorted(f["person_ids"])],
            time_s=f["observation_time_s"], start_s=None, contact_s=None, end_s=None,
            start_frame_id=f["frame_id"], end_frame_id=alert["last_forecast"]["frame_id"],
            predicted_window=PredictedWindow(from_s=f["observation_time_s"], to_s=f["horizon_end_time_s"],
                                             horizon_s=f["horizon_s"]),
            model_score=f["score"], score_kind="softmax_score_not_verified_probability",
            model_version=f["model_version"], alert_id=alert["id"],
            clip=None if clip["state"] == "disabled" else ClipReference(state=clip["state"], url=clip["url"]),
            viewer_url=viewer_url(job_id, f["observation_time_s"])))
    return events


# ---- contacts ------------------------------------------------------------------------------
def read_feature_frames(path: Path):
    """Yield DIP-52 frame records; raises ValueError on an incompatible schema."""
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            record = json.loads(line)
            if record.get("record_type") == "schema" and record.get("schema_version") != SCHEMA_VERSION:
                raise ValueError("incompatible feature schema")
            if record.get("record_type") == "frame":
                yield record


def detect_touches(job_id, frames, *, max_distance=TOUCH_MAX_DISTANCE, min_samples=TOUCH_MIN_SAMPLES,
                   max_gap=TOUCH_MAX_GAP_SAMPLES) -> list[ObjectEvent]:
    """Touch = a visible wrist within ``max_distance`` of the object box for >= K consecutive samples.

    Only single-person candidates are used, so the touch has one known actor. A masked (missing)
    distance never counts as contact; an absent candidate breaks the run. Qualifying runs of the
    same person/object separated by <= ``max_gap`` samples are merged into one touch.
    """
    close: dict[tuple[int, int], list[tuple[int, int, float]]] = {}
    classes: dict[int, str] = {}
    for index, frame in enumerate(frames):
        for candidate in frame.get("candidates", []):
            if len(candidate.get("person_ids", [])) != 1 or candidate.get("object_class") not in ("laptop", "backpack", "suitcase"):
                continue
            values, mask = candidate["values"], candidate["mask"]
            if any(mask[i] is True and values[i] <= max_distance for i in WRIST_DISTANCE):
                key = (candidate["object_id"], candidate["person_ids"][0])
                close.setdefault(key, []).append((index, frame["frame_id"], frame["timestamp_s"]))
                classes[candidate["object_id"]] = candidate["object_class"]
    events = []
    for (object_id, person_id), samples in close.items():
        runs = []  # consecutive sample runs
        for sample in samples:
            if runs and sample[0] == runs[-1][-1][0] + 1:
                runs[-1].append(sample)
            else:
                runs.append([sample])
        merged = []
        for run in (r for r in runs if len(r) >= min_samples):
            if merged and run[0][0] - merged[-1][-1][0] - 1 <= max_gap:
                merged[-1].extend(run)
            else:
                merged.append(list(run))
        for run in merged:
            (_, first_frame, start), (_, last_frame, end) = run[0], run[-1]
            events.append(ObjectEvent(
                event_id=f"contact-{object_id}-{person_id}-{first_frame}", job_id=job_id, kind="touch",
                source="contact", review_state="detected",
                object=EventObject(object_id=object_id, object_class=classes[object_id]),
                participants=[Participant(person_id=person_id, role="actor")],
                time_s=start, start_s=start, contact_s=start, end_s=end,
                start_frame_id=first_frame, end_frame_id=last_frame, viewer_url=viewer_url(job_id, start)))
    return events


# ---- query ---------------------------------------------------------------------------------
def viewer_url(job_id, seconds) -> str:
    return f"#/jobs/{job_id}?t={round(seconds, 3):g}"


def select(events: Iterable[ObjectEvent], query: EventQuery) -> list[ObjectEvent]:
    """Interval rule: time_s in [start_s, end_s], both edges inclusive."""
    chosen = [e for e in events
              if e.kind in query.kinds and e.source in query.sources
              and (query.object_class is None or e.object.object_class == query.object_class)
              and (query.object_id is None or e.object.object_id == query.object_id)
              and (query.start_s is None or e.time_s >= query.start_s)
              and (query.end_s is None or e.time_s <= query.end_s)
              and (e.source != "annotation" or query.include_unreviewed or e.review_state == "confirmed")]
    return sorted(chosen, key=lambda e: (e.time_s, KINDS.index(e.kind), SOURCES.index(e.source), e.event_id))


def counts(events: list[ObjectEvent]) -> EventCounts:
    return EventCounts(by_kind={k: sum(e.kind == k for e in events) for k in KINDS},
                       by_source={s: sum(e.source == s for e in events) for s in SOURCES})
