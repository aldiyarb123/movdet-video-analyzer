
import json
from pathlib import Path

import jsonschema


SCHEMA_PATH = (
    Path(__file__).resolve().parents[1]
    / "docs"
    / "schemas"
    / "action-anticipation"
    / "annotation.schema.json"
)

with SCHEMA_PATH.open(encoding="utf-8") as schema_file:
    SCHEMA = json.load(schema_file)

VALIDATOR = jsonschema.Draft202012Validator(SCHEMA)


def base_annotation():
    """Минимальная корректная аннотация для тестирования."""
    return {
        "source_video_id": "video_001",
        "session_id": "session_001",
        "participant_ids": ["person_01"],
        "object_id": "object_01",
        "object_category": "backpack",
        "action": "pickup",
        "contact_time": 2.0,
        "completion_time": 2.8,
        "visibility": "clear",
        "outcome": "completed",
        "annotation_status": "confirmed",
    }


def test_valid_pickup():
    annotation = base_annotation()

    VALIDATOR.validate(annotation)


def test_valid_handover():
    annotation = base_annotation()
    annotation.update({
        "action": "handover",
        "participant_ids": ["person_01", "person_02"],
        "giver_id": "person_01",
        "receiver_id": "person_02",
        "receiver_contact_time": 3.0,
        "completion_time": 3.5,
    })

    VALIDATOR.validate(annotation)


def test_valid_no_event():
    annotation = base_annotation()
    annotation.update({
        "action": "no_event",
        "contact_time": None,
        "completion_time": None,
        "outcome": "no_event",
    })

    VALIDATOR.validate(annotation)


def test_invalid_action_is_rejected():
    annotation = base_annotation()
    annotation["action"] = "throw"

    assert not VALIDATOR.is_valid(annotation)


def test_missing_required_field_is_rejected():
    annotation = base_annotation()
    del annotation["source_video_id"]

    assert not VALIDATOR.is_valid(annotation)


def test_handover_without_receiver_is_rejected():
    annotation = base_annotation()
    annotation.update({
        "action": "handover",
        "participant_ids": ["person_01", "person_02"],
        "giver_id": "person_01",
        "receiver_contact_time": 3.0,
        "completion_time": 3.5,
    })

    assert not VALIDATOR.is_valid(annotation)


def test_handover_without_receiver_contact_time_is_rejected():
    annotation = base_annotation()
    annotation.update({
        "action": "handover",
        "participant_ids": ["person_01", "person_02"],
        "giver_id": "person_01",
        "receiver_id": "person_02",
        "completion_time": 3.5,
    })

    assert not VALIDATOR.is_valid(annotation)


def test_handover_with_null_receiver_contact_time_is_rejected():
    annotation = base_annotation()
    annotation.update({
        "action": "handover",
        "participant_ids": ["person_01", "person_02"],
        "giver_id": "person_01",
        "receiver_id": "person_02",
        "receiver_contact_time": None,
        "completion_time": 3.5,
    })

    assert not VALIDATOR.is_valid(annotation)


def test_pickup_cannot_have_cancelled_outcome():
    annotation = base_annotation()
    annotation["outcome"] = "cancelled"

    assert not VALIDATOR.is_valid(annotation)
