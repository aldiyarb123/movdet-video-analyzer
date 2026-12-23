import csv
import json
from pathlib import Path

import pytest

from src.data.aa_agreement import take_rows, write_register

EXAMPLE = Path("docs/action-anticipation/label-comparison.example.json")


def test_pilot_register_keeps_handover_receiver_and_empty_negative_frames(tmp_path):
    summary = write_register([EXAMPLE], tmp_path)
    assert summary["complete"] is False
    assert summary["takes"][0]["absolute_contact_deltas_frames"] == [3, 6]
    with (tmp_path / "agreement.csv").open(newline="") as handle:
        pickup, handover, negative, unmatched = csv.DictReader(handle)
        assert (pickup["target_field"], pickup["target_delta_frames"]) == ("contact_time", "3")
        assert (handover["target_field"], handover["target_delta_frames"]) == ("receiver_contact_time", "6")
        assert negative["target_frame_a"] == unmatched["action_agreement"] == ""


def test_copied_label_and_duplicate_take_are_rejected(tmp_path):
    report = json.loads(EXAMPLE.read_text())
    report["labels"]["b"]["sha256"] = report["labels"]["a"]["sha256"]
    report["labels"]["b"]["file_name"] = report["labels"]["a"]["file_name"]
    with pytest.raises(ValueError, match="same label file"):
        take_rows(report)
    with pytest.raises(ValueError, match="Multiple comparisons"):
        write_register([EXAMPLE, EXAMPLE], tmp_path)


def test_independent_exports_with_identical_annotations_are_reported(tmp_path):
    report = json.loads(EXAMPLE.read_text())
    report["labels"]["b"] = {**report["labels"]["a"], "file_name": "S001_R01.b.json"}
    pair = report["pairs"][0]
    for field, value in list(pair.items()):
        if field.startswith("a_"):
            pair["b_" + field[2:]] = value
    report["pairs"] = [pair]
    for label in report["labels"].values():
        label["annotations"] = 1
    comparison = tmp_path / "comparison.json"
    comparison.write_text(json.dumps(report))

    summary = write_register([comparison], tmp_path, expected_takes=1)

    assert summary["complete"] is True
    assert summary["takes"][0]["identical_label_contents"] is True
    assert summary["takes"][0]["absolute_contact_deltas_frames"] == [0]
