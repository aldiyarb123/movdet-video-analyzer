"""Deterministic diagnostic fixtures in the public annotation/feature contracts.

These rows are fabricated signals, not measurements of human action quality.
The ``fixture`` schema provenance keeps exported models marked ``test_fixture``.
No recording in this fixture is assigned to the held-out test split.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

from src.evaluation.aa_baseline import WRISTS
from src.vision.interaction_features import FEATURE_NAMES, SCHEMA_VERSION, FeatureConfig


def _annotation(video: str, action: str, target: float, object_id: str = "object_01") -> dict:
    event = {
        "source_video_id": video,
        "session_id": video.split("_")[0],
        "participant_ids": ["person_01"],
        "object_id": object_id,
        "object_category": "backpack",
        "action": action,
        "contact_time": target,
        "completion_time": target + 0.7,
        "visibility": "clear",
        "outcome": "completed",
        "annotation_status": "confirmed",
        "notes": "Fabricated diagnostic fixture; not a real RGB annotation.",
    }
    if action == "handover":
        event.update({
            "participant_ids": ["person_01", "person_02"],
            "contact_time": target - 0.5,
            "receiver_contact_time": target,
            "giver_id": "person_01",
            "receiver_id": "person_02",
        })
    return event


def _candidate(time_s: float, object_id: int, people: tuple[int, ...], contacts: list[float]) -> dict:
    values = [0.5] * len(FEATURE_NAMES)
    distance, speed = 0.6, 0.0
    for target in contacts:
        if target - 2.0 <= time_s < target:
            distance, speed = round(0.05 * (target - time_s), 6), 0.05
    for d, v in WRISTS:
        values[d], values[v] = 0.9, 0.0
    values[WRISTS[0][0]], values[WRISTS[0][1]] = distance, speed
    return {
        "object_id": object_id,
        "person_ids": list(people),
        "object_class": "backpack",
        "values": values,
        "mask": [True] * len(FEATURE_NAMES),
        "data_quality": [],
        "history_count": 30,
        "ready": True,
    }


def write_fixture(root: Path) -> Path:
    """Write four split-isolated, reviewed synthetic recordings; return manifest.

    The directory must not contain an earlier fixture. Exclusive file creation
    prevents a retry from silently replacing previously frozen input bytes.
    """
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    (root / "labels").mkdir(exist_ok=True)
    (root / "features").mkdir(exist_ok=True)
    recordings = [
        ("FIXTRAINP_R01", "train", [_annotation("FIXTRAINP_R01", "pickup", 6.0),
                                    _annotation("FIXTRAINP_R01", "pickup", 11.0)],
         [(3, (1,), [6.0, 11.0])]),
        ("FIXTRAINH_R01", "train", [_annotation("FIXTRAINH_R01", "handover", 8.0)],
         [(3, (1, 2), [8.0])]),
        ("FIXVAL_R01", "val", [_annotation("FIXVAL_R01", "pickup", 6.0),
                                _annotation("FIXVAL_R01", "handover", 10.0, "object_02")],
         [(3, (1,), [6.0]), (4, (1, 2), [10.0])]),
        ("FIXCONT_R01", "continuous", [],
         [(3, (1,), []), (4, (1, 2), [])]),
    ]
    schema = {
        "record_type": "schema",
        "schema_version": SCHEMA_VERSION,
        "feature_names": list(FEATURE_NAMES),
        "config": FeatureConfig().to_dict(),
        "pose_model": "yolo11n-pose.pt",
        "pose_confidence": 0.25,
        "ultralytics_version": "fixture",
    }
    manifest = root / "manifest.csv"
    with manifest.open("x", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(["source_video_id", "session_id", "source", "modality", "split",
                         "label_path", "features_path"])
        for video, split, annotations, candidates in recordings:
            label = {
                "source_video_id": video,
                "session_id": video.split("_")[0],
                "reviewed": True,
                "track_ids": {"person_01": 1, "person_02": 2, "object_01": 3, "object_02": 4},
                "annotations": annotations,
            }
            with (root / "labels" / f"{video}.json").open("x", encoding="utf-8") as labels:
                json.dump(label, labels, sort_keys=True, indent=2)
                labels.write("\n")
            with (root / "features" / f"{video}.jsonl").open("x", encoding="utf-8") as features:
                features.write(json.dumps(schema, sort_keys=True) + "\n")
                for i in range(140):
                    time_s = round(i / 10.0, 3)
                    frame = {
                        "record_type": "frame", "schema_version": SCHEMA_VERSION,
                        "source_id": video, "frame_id": i * 3, "timestamp_s": time_s,
                        "timestamp_source": "video", "width": 1280, "height": 720,
                        "poses": [], "data_quality": [],
                        "candidates": [_candidate(time_s, obj, people, targets)
                                       for obj, people, targets in candidates],
                    }
                    features.write(json.dumps(frame, sort_keys=True) + "\n")
                features.write(json.dumps({"record_type": "end", "complete": True,
                                           "feature_frames": 140}, sort_keys=True) + "\n")
            writer.writerow([video, video.split("_")[0], "diagnostic_fixture", "rgb", split,
                             f"labels/{video}.json", f"features/{video}.jsonl"])
    return manifest
