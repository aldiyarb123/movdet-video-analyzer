"""Synthetic DIP-47 annotations and DIP-52 feature caches for DIP-53 tests; no real data."""

from __future__ import annotations

import csv
import json
from pathlib import Path

from src.vision.interaction_features import FEATURE_NAMES, SCHEMA_VERSION, FeatureConfig

FPS_SAMPLE = 10.0  # DIP-52 default: 10 Hz, 3 s history -> 30 rows
N = len(FEATURE_NAMES)


def schema_record(**overrides) -> dict:
    record = {
        "record_type": "schema",
        "schema_version": SCHEMA_VERSION,
        "feature_names": list(FEATURE_NAMES),
        "config": FeatureConfig().to_dict(),
        "pose_model": "yolo11n-pose.pt",
        "pose_confidence": 0.25,
        "ultralytics_version": "test",
    }
    record.update(overrides)
    return record


def candidate(object_id: int, person_ids, *, value: float = 0.5, ready: bool = True,
              masked_value: float | None = None) -> dict:
    values = [value] * N
    mask = [True] * N
    if masked_value is not None:  # last feature is unavailable: value stored, mask false
        values[-1], mask[-1] = masked_value, False
    return {"object_id": object_id, "person_ids": list(person_ids), "object_class": "backpack",
            "values": values, "mask": mask, "data_quality": [], "history_count": 30, "ready": ready}


def write_features(path: Path, source_id: str, seconds: float = 20.0, candidates=None,
                   *, complete: bool = True, schema: dict | None = None) -> Path:
    """One frame record every 0.1 s. ``candidates(i, t)`` returns that frame's candidates."""

    candidates = candidates or (lambda i, t: [candidate(3, [1])])
    path.parent.mkdir(parents=True, exist_ok=True)
    frames = int(round(seconds * FPS_SAMPLE))
    lines = [schema or schema_record()]
    for i in range(frames):
        t = round(i / FPS_SAMPLE, 3)
        lines.append({"record_type": "frame", "schema_version": SCHEMA_VERSION, "source_id": source_id,
                      "frame_id": i * 3, "timestamp_s": t, "timestamp_source": "video",
                      "width": 1280, "height": 720, "poses": [],
                      "candidates": candidates(i, t), "data_quality": []})
    if complete:
        lines.append({"record_type": "end", "complete": True, "feature_frames": frames})
    path.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
    return path


def pickup(vid: str, contact: float, completion: float, **extra) -> dict:
    ann = {"source_video_id": vid, "session_id": vid.split("_")[0],
           "participant_ids": ["person_01"], "object_id": "object_01",
           "object_category": "backpack", "action": "pickup", "contact_time": contact,
           "completion_time": completion, "visibility": "clear", "outcome": "completed",
           "annotation_status": "confirmed"}
    ann.update(extra)
    return ann


def handover(vid: str, contact: float, receiver_contact: float, completion: float, **extra) -> dict:
    ann = pickup(vid, contact, completion)
    ann.update({"action": "handover", "participant_ids": ["person_01", "person_02"],
                "giver_id": "person_01", "receiver_id": "person_02",
                "receiver_contact_time": receiver_contact})
    ann.update(extra)
    return ann


def cancelled(vid: str, **extra) -> dict:
    ann = pickup(vid, 0, 0)
    ann.update({"action": "no_event", "contact_time": None, "completion_time": None,
                "outcome": "cancelled"})
    ann.update(extra)
    return ann


TRACKS = {"person_01": 1, "person_02": 2, "object_01": 3}


def write_dataset(root: Path, recordings: list[dict]) -> Path:
    """Each recording: vid, split, annotations, optional modality, tracks, features kwargs/skip."""

    root.mkdir(parents=True, exist_ok=True)
    manifest = root / "manifest.csv"
    with manifest.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["source_video_id", "session_id", "source", "modality", "split",
                         "label_path", "features_path"])
        for rec in recordings:
            vid = rec["vid"]
            session = rec.get("session", vid.split("_")[0])
            label = {"source_video_id": vid, "session_id": session,
                     "track_ids": rec.get("tracks", TRACKS),
                     "annotations": rec.get("annotations", [])}
            (root / "labels").mkdir(parents=True, exist_ok=True)
            (root / "labels" / f"{vid}.json").write_text(json.dumps(label), encoding="utf-8")
            modality = rec.get("modality", "rgb")
            if modality == "rgb" and not rec.get("no_features"):
                write_features(root / "features" / f"{vid}.jsonl", vid, **rec.get("features", {}))
            writer.writerow([vid, session, rec.get("source", "own"), modality, rec["split"],
                             f"labels/{vid}.json", f"features/{vid}.jsonl"])
    return manifest
