"""Aggregate independent DIP-76 comparisons into the DIP-67 take register."""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

FORMAT = "motionscope-label-comparison-v1"
TARGETS = {"pickup": "contact_time", "handover": "receiver_contact_time"}
COLUMNS = (
    "source_video_id", "fps", "pair", "status", "action_a", "action_b",
    "action_agreement", "outcome_a", "outcome_b", "target_field",
    "target_frame_a", "target_frame_b", "target_delta_frames",
)


def take_rows(report):
    if report["format"] != FORMAT:
        raise ValueError("Expected a DIP-76 comparison export")
    take_id = report["source_video_id"]
    a, b = (report["labels"][side] for side in ("a", "b"))
    if not take_id or any(x["source_video_id"] != take_id for x in (a, b)):
        raise ValueError("Both labels must refer to the same source take")
    if a["session_id"] != b["session_id"] or not a["sha256"] or not b["sha256"]:
        raise ValueError("Both exports need matching session IDs and label hashes")
    if a["sha256"] == b["sha256"] and (
        not a.get("file_name") or not b.get("file_name") or a["file_name"] == b["file_name"]
    ):
        raise ValueError(f"{take_id}: the same label file was supplied twice")
    if a["validation_errors"] or b["validation_errors"]:
        raise ValueError(f"{take_id}: fix label validation errors before scoring")
    fps = report["settings"]["fps"]
    if not 0 < fps < float("inf"):
        raise ValueError(f"{take_id}: the original video FPS is required")
    rows = []
    for pair in report["pairs"]:
        status = pair["status"]
        action_a, action_b = pair["a_action"], pair["b_action"]
        outcome_a, outcome_b = pair["a_outcome"], pair["b_outcome"]
        agreement = action_a == action_b if status == "matched" else None
        field = TARGETS.get(action_a) if agreement and outcome_a == outcome_b == "completed" else None
        frame_a = frame_b = delta = None
        if field:
            if any(pair[f"{side}_target_field"] != field for side in ("a", "b")):
                raise ValueError(f"{take_id}: wrong timing field for {action_a}")
            frame_a, frame_b = pair["a_target_frame"], pair["b_target_frame"]
            if any(type(frame) is not int or frame < 0 for frame in (frame_a, frame_b)):
                raise ValueError(f"{take_id}: missing or invalid original target frame")
            delta = frame_b - frame_a
        rows.append(dict(zip(COLUMNS, (
            take_id, fps, pair["pair"], status, action_a, action_b, agreement,
            outcome_a, outcome_b, field, frame_a, frame_b, delta,
        ))))
    if not rows:
        raise ValueError(f"{take_id}: record an explicit no-event episode for a negative take")
    return take_id, rows


def write_register(exports, destination, expected_takes=9):
    if expected_takes < 1:
        raise ValueError("Expected take count must be positive")
    takes = {}
    identical_exports = set()
    for path in exports:
        report = json.loads(path.read_text(encoding="utf-8"))
        take_id, rows = take_rows(report)
        if take_id in takes:
            raise ValueError(f"Multiple comparisons for {take_id}")
        takes[take_id] = rows
        if report["labels"]["a"]["sha256"] == report["labels"]["b"]["sha256"]:
            identical_exports.add(take_id)
    if len(takes) > expected_takes:
        raise ValueError(f"Expected at most {expected_takes} distinct takes")
    rows = [row for take_id in sorted(takes) for row in takes[take_id]]
    summary = {
        "expected_takes": expected_takes,
        "compared_takes": len(takes),
        "complete": len(takes) == expected_takes,
        "takes": [
            {
                "source_video_id": take_id,
                "matched_episodes": sum(row["status"] == "matched" for row in take),
                "unmatched_episodes": sum(row["status"] != "matched" for row in take),
                "action_agreement": all(row["action_agreement"] is True for row in take),
                "identical_label_contents": take_id in identical_exports,
                "absolute_contact_deltas_frames": [
                    abs(row["target_delta_frames"])
                    for row in take if row["target_delta_frames"] is not None
                ],
            }
            for take_id, take in sorted(takes.items())
        ],
    }
    destination.mkdir(parents=True, exist_ok=True)
    with (destination / "agreement.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    (destination / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("comparisons", type=Path, nargs="+")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--expected-takes", type=int, default=9)
    args = parser.parse_args()
    try:
        summary = write_register(args.comparisons, args.out, args.expected_takes)
    except (KeyError, TypeError, ValueError, OSError) as exc:
        parser.error(str(exc))
    print(f"{summary['compared_takes']}/{summary['expected_takes']} takes compared")


if __name__ == "__main__":
    main()
