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
    with pytest.raises(ValueError, match="same label file"):
        take_rows(report)
    with pytest.raises(ValueError, match="Multiple comparisons"):
        write_register([EXAMPLE, EXAMPLE], tmp_path)
