"""Load and validate action-anticipation annotations and the dataset manifest (DIP-53).

Acceptance criterion 1: schema, IDs, timestamps, contact and frame alignment
are validated; ambiguous examples are kept and reported separately.

One label file per source recording (``annotations/aa/labels/<source_video_id>.json``)::

    {
      "source_video_id": "S001_R01",
      "session_id": "S001",
      "track_ids": {"person_01": 1, "object_01": 3},
      "annotations": [ <DIP-47 annotation objects> ]
    }

Every item in ``annotations`` must validate against
``docs/schemas/action-anticipation/annotation.schema.json`` (DIP-47).
``track_ids`` links annotation participant/object IDs to the tracker IDs in
the DIP-52 feature cache of the same recording. It is ground truth metadata,
never a model input.
"""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from pathlib import Path

import jsonschema

ROOT = Path(__file__).resolve().parents[2]
ANNOTATION_SCHEMA = ROOT / "docs" / "schemas" / "action-anticipation" / "annotation.schema.json"

POSITIVE_ACTIONS = ("pickup", "handover")
SPLITS = frozenset({"train", "val", "test", "continuous"})
MODALITIES = frozenset({"rgb", "skeleton3d"})
MANIFEST_COLUMNS = (
    "source_video_id",
    "session_id",
    "source",
    "modality",
    "split",
    "label_path",
    "features_path",
)


@dataclass(frozen=True)
class Event:
    """One annotated activity, resolved to tracker IDs."""

    action: str  # pickup | handover | no_event
    outcome: str
    status: str  # confirmed | ambiguous | review_required
    object_track: int
    person_tracks: frozenset[int]
    target_time: float | None  # pickup: contact_time; handover: receiver_contact_time
    completion_time: float | None
    receiver_track: int | None = None

    @property
    def positive(self) -> bool:
        return self.action in POSITIVE_ACTIONS and self.outcome == "completed"

    @property
    def confirmed(self) -> bool:
        return self.status == "confirmed"


@dataclass(frozen=True)
class Recording:
    source_video_id: str
    session_id: str
    source: str
    modality: str
    split: str
    features_path: Path
    events: tuple[Event, ...]


@dataclass
class ValidationReport:
    errors: list[str] = field(default_factory=list)
    ambiguous: list[str] = field(default_factory=list)  # "<video>#<index>"

    @property
    def ok(self) -> bool:
        return not self.errors


def _validator() -> jsonschema.Draft202012Validator:
    schema = json.loads(ANNOTATION_SCHEMA.read_text(encoding="utf-8"))
    return jsonschema.Draft202012Validator(schema)


def parse_label_file(data: dict, report: ValidationReport, where: str) -> tuple[Event, ...] | None:
    """Validate one label file; return resolved events or None on error."""

    before = len(report.errors)
    if "reviewed" in data and data["reviewed"] is not True:
        report.errors.append(f"{where}: annotation review is pending; finish labels/track IDs before training")
        return None
    for key in ("source_video_id", "session_id", "track_ids", "annotations"):
        if key not in data:
            report.errors.append(f"{where}: missing field '{key}'")
    if len(report.errors) > before:
        return None
    tracks = data["track_ids"]
    if not isinstance(tracks, dict) or not all(
        isinstance(v, int) and not isinstance(v, bool) for v in tracks.values()
    ):
        report.errors.append(f"{where}: track_ids must map annotation IDs to integer tracker IDs")
        return None

    validator = _validator()
    events: list[Event] = []
    for i, ann in enumerate(data["annotations"]):
        p = f"{where} annotation #{i}: "
        problems = sorted(validator.iter_errors(ann), key=lambda e: list(e.path))
        if problems:
            report.errors.extend(p + e.message for e in problems)
            continue
        if ann["source_video_id"] != data["source_video_id"] or ann["session_id"] != data["session_id"]:
            report.errors.append(p + "source_video_id/session_id differ from the label file")
            continue
        missing = [x for x in [ann["object_id"], *ann["participant_ids"]] if x not in tracks]
        if missing:
            report.errors.append(p + f"no track_ids entry for {missing}")
            continue

        contact, completion = ann["contact_time"], ann["completion_time"]
        receiver_contact = ann.get("receiver_contact_time")
        if ann["action"] == "pickup" and not contact <= completion:
            report.errors.append(p + "contact_time must be <= completion_time")
            continue
        if ann["action"] == "handover":
            if not contact <= receiver_contact <= completion:
                report.errors.append(
                    p + "handover needs contact_time <= receiver_contact_time <= completion_time"
                )
                continue
            if ann["giver_id"] == ann["receiver_id"] or not {
                ann["giver_id"],
                ann["receiver_id"],
            } <= set(ann["participant_ids"]):
                report.errors.append(p + "giver and receiver must be two different participants")
                continue
        if ann["annotation_status"] != "confirmed" or ann["outcome"] == "ambiguous":
            report.ambiguous.append(f"{data['source_video_id']}#{i}")

        target = receiver_contact if ann["action"] == "handover" else contact
        events.append(
            Event(
                action=ann["action"],
                outcome=ann["outcome"],
                status=ann["annotation_status"],
                object_track=tracks[ann["object_id"]],
                person_tracks=frozenset(tracks[x] for x in ann["participant_ids"]),
                target_time=target,
                completion_time=completion,
                receiver_track=tracks[ann["receiver_id"]] if ann["action"] == "handover" else None,
            )
        )
    if len(report.errors) > before:
        return None
    return tuple(events)


def load_dataset(manifest_path: Path) -> tuple[list[Recording], ValidationReport]:
    """Read the manifest and all label files. Recordings with errors are not returned."""

    manifest_path = Path(manifest_path)
    base = manifest_path.parent
    report = ValidationReport()
    recordings: list[Recording] = []
    session_split: dict[str, str] = {}
    seen: set[str] = set()

    with manifest_path.open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        missing = [c for c in MANIFEST_COLUMNS if c not in (reader.fieldnames or [])]
        if missing:
            report.errors.append(f"manifest: missing columns {missing}")
            return [], report
        rows = list(reader)

    for row in rows:
        vid = row["source_video_id"]
        where = f"manifest {vid}"
        if vid in seen:
            report.errors.append(f"{where}: duplicate source_video_id")
            continue
        seen.add(vid)
        if row["split"] not in SPLITS:
            report.errors.append(f"{where}: split must be one of {sorted(SPLITS)}")
            continue
        if row["modality"] not in MODALITIES:
            report.errors.append(f"{where}: modality must be one of {sorted(MODALITIES)}")
            continue
        previous = session_split.setdefault(row["session_id"], row["split"])
        if previous != row["split"]:
            report.errors.append(
                f"{where}: session {row['session_id']} is in both '{previous}' and '{row['split']}'"
            )
            continue
        label_path = base / row["label_path"]
        if not label_path.is_file():
            report.errors.append(f"{where}: label file not found: {row['label_path']}")
            continue
        data = json.loads(label_path.read_text(encoding="utf-8"))
        if data.get("source_video_id") != vid or data.get("session_id") != row["session_id"]:
            report.errors.append(f"{where}: label file IDs differ from the manifest")
            continue
        events = parse_label_file(data, report, row["label_path"])
        if events is None:
            continue
        recordings.append(
            Recording(
                source_video_id=vid,
                session_id=row["session_id"],
                source=row["source"],
                modality=row["modality"],
                split=row["split"],
                features_path=base / row["features_path"],
                events=events,
            )
        )
    return recordings, report
