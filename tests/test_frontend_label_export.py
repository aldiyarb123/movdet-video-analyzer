"""DIP-50: the annotation screen's export is accepted by the DIP-53 label loader.

The fixture is produced byte-for-byte by the frontend export
(`frontend/src/api/aa/validation.test.ts` compares `serializeLabelFile` output
with it), so this test checks the actual hand-off format, not a hand-written copy.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

from src.data.aa_labels import ValidationReport, parse_label_file

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "frontend" / "src" / "api" / "aa" / "__fixtures__" / "label-file.example.json"


def load_fixture() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def test_frontend_export_is_accepted_by_the_loader():
    data = load_fixture()
    report = ValidationReport()
    events = parse_label_file(data, report, FIXTURE.name)

    assert report.ok, report.errors
    assert events is not None and len(events) == len(data["annotations"]) == 4
    pickup, handover, cancelled, ambiguous = events

    assert pickup.positive and pickup.target_time == 3.2 and pickup.object_track == 3
    # Handover target is the receiver's first contact; the receiver maps to its tracker ID.
    assert handover.positive and handover.target_time == 11.48 and handover.receiver_track == 2
    assert not cancelled.positive and cancelled.outcome == "cancelled" and cancelled.target_time is None
    assert not ambiguous.positive and ambiguous.outcome == "ambiguous"
    # Not-confirmed and ambiguous annotations are reported separately, not dropped.
    assert report.ambiguous == ["S001_R01#1", "S001_R01#3"]


def test_loader_rejects_what_the_frontend_also_rejects():
    data = load_fixture()
    broken = copy.deepcopy(data)
    broken["annotations"][0]["contact_time"] = 5.0  # after completion_time 4.04
    del broken["track_ids"]["person_02"]

    report = ValidationReport()
    assert parse_label_file(broken, report, FIXTURE.name) is None
    assert any("contact_time must be <= completion_time" in e for e in report.errors)
    assert any("no track_ids entry for ['person_02']" in e for e in report.errors)
