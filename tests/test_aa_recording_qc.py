"""Recording QC consumes native DIP-52 exports and works before labels exist."""

import json

import pytest

from src.data.aa_features import FeatureCacheError
from src.data.aa_recording_qc import inspect_recording, main
from tests.aa_helpers import candidate, schema_record, write_features


def test_intervals_preserve_original_clock_and_actor_ids(tmp_path):
    def rows(i, _):
        if i == 2:
            return []
        person = 5 if i == 6 else 2
        flags = {4: ["missing_pose", "poor_visibility"], 5: ["possible_id_switch", "identity_history"]}
        return [dict(candidate(7, [person]), ready=i not in flags, data_quality=flags.get(i, []))]

    schema = schema_record()
    schema["config"]["history_s"] = 0.2  # Two 10 Hz samples per QC/GRU window
    features = write_features(tmp_path / "f.jsonl", "take", 0.8, rows, schema=schema)
    report = inspect_recording("take", features)
    assert report["verdict"] == "keep"
    a, b = report["candidates"]
    assert (a["object_id"], a["person_ids"], a["object_class"]) == (7, [2], "backpack")
    assert (a["sampled_rows"], a["ready_rows"]) == (6, 4)
    assert a["quality_flags"] == {"missing_pose": 1, "poor_visibility": 1,
                                  "possible_id_switch": 1, "identity_history": 1}
    assert a["ready_intervals"] == [
        {"first_frame": 0, "last_frame": 3, "start_s": 0.0, "end_s": 0.1, "ready_rows": 2},
        {"first_frame": 9, "last_frame": 9, "start_s": 0.3, "end_s": 0.3, "ready_rows": 1},
        {"first_frame": 21, "last_frame": 21, "start_s": 0.7, "end_s": 0.7, "ready_rows": 1},
    ]
    assert b["person_ids"] == [5]
    assert b["ready_intervals"][0]["first_frame"] == 18
    assert b["usable_intervals"] == []  # one row for this participant


@pytest.mark.parametrize("rows", [1, 2, 29, 30, 31])
def test_extractor_ready_with_cropped_or_complete_history(tmp_path, rows):
    f = write_features(tmp_path / "f.jsonl", "take", rows / 10)
    report = inspect_recording("take", f)
    item = report["candidates"][0]
    assert item["ready_rows"] == rows
    assert item["usable_rows"] == max(0, rows - 29)
    assert item["cached_history_issues"] == {"incomplete_cached_history": min(29, rows)}
    if rows < 30:
        assert report["verdict"] == "reshoot"
        assert "incomplete_cached_history" in report["reasons"]
        assert not item["usable_intervals"]
    else:
        assert report["verdict"] == "keep"
        assert item["usable_intervals"][0]["first_frame"] == 87
        assert item["usable_intervals"][0]["end_s"] == (rows - 1) / 10


def test_warmup_rows_supply_verified_prefix(tmp_path):
    def rows(i, _):
        return [dict(candidate(7, [2], ready=i == 29), data_quality=[] if i == 29 else ["warmup"])]
    f = write_features(tmp_path / "f.jsonl", "take", 3.0, rows)
    report = inspect_recording("take", f)
    assert report["verdict"] == "keep"
    candidate_report = report["candidates"][0]
    assert candidate_report["ready_rows"] == candidate_report["usable_rows"] == 1
    assert candidate_report["usable_intervals"][0]["start_s"] == 2.9


def test_full_row_count_with_overlong_span_is_unusable(tmp_path):
    f = write_features(tmp_path / "f.jsonl", "take", 3)
    rows = [json.loads(line) for line in f.read_text().splitlines()]
    rows[-2]["timestamp_s"] = 3.2  # The trainer admits at most 3 + 1.5 / 10 seconds
    f.write_text("".join(json.dumps(row) + "\n" for row in rows))
    report = inspect_recording("take", f)
    assert report["verdict"] == "reshoot"
    assert report["candidates"][0]["cached_history_issues"]["cached_history_span_exceeded"] == 1
    assert "cached_history_span_exceeded" in report["reasons"]


def test_time_gap_and_frame_only_quality(tmp_path):
    f = write_features(tmp_path / "f.jsonl", "take", 0.3)
    lines = [json.loads(line) for line in f.read_text().splitlines()]
    lines[-2].update(timestamp_s=1.1, data_quality=["time_gap"])
    # A missing sampling bucket must split intervals even in imported fixtures
    # whose ready flag has not been reset at the gap.
    f.write_text("".join(json.dumps(line) + "\n" for line in lines))
    result = inspect_recording("take", f)
    assert [i["ready_rows"] for i in result["candidates"][0]["ready_intervals"]] == [2, 1]
    assert result["frame_quality_flags"] == {"time_gap": 1}


def test_short_poor_pose_report_and_source_rejection(tmp_path):
    def poor_pose(i, _):
        return [dict(candidate(3, [2], ready=False), data_quality=["warmup", "missing_pose"])]
    f = write_features(tmp_path / "features.jsonl", "take", 0.3, poor_pose)
    report = inspect_recording("take", f)
    assert report["verdict"] == "reshoot"
    assert report["reasons"] == ["no_ready_history", "missing_pose", "warmup"]
    assert report["candidates"][0]["ready_intervals"] == []
    assert report["candidates"][0]["quality_flags"] == {"warmup": 3, "missing_pose": 3}
    with pytest.raises(FeatureCacheError, match="belongs to"):
        inspect_recording("other", f)


@pytest.mark.parametrize(("tracks", "minimum", "status", "reason"), [
    (None, 1, "unknown", "target_track_unknown"),
    ([{"class": "backpack"}], 1, "present", "target_tracked_without_candidate"),
    ([{"class": "person"}], 1, "absent_from_tracks", "no_target_track"),
    ([{"class": "person"}], 3, "unknown", "target_track_unknown"),
    ([{}], 1, "unknown", "target_track_unknown"),
    ([{"class": "unknown"}], 1, "unknown", "target_track_unknown"),
])
def test_optional_track_evidence(tmp_path, tracks, minimum, status, reason):
    f = write_features(tmp_path / "f.jsonl", "take", 0.3, lambda i, t: [])
    path = None
    if tracks is not None:
        path = tmp_path / "take.json"  # canonical legacy track file, original video may have any name
        path.write_text(json.dumps({"video": "original.mov", "tracks": tracks,
                                    "params": {"classes": ["person", "backpack"], "min_detections": minimum}}))
    report = inspect_recording("take", f, path, "backpack")
    assert report["target_tracks"] == {"backpack": status}
    assert report["verdict"] == "reshoot"
    assert reason in report["reasons"]


def test_scope_does_not_accept_other_object_or_mixed_sources(tmp_path):
    f = write_features(tmp_path / "f.jsonl", "take", 0.2)
    assert inspect_recording("take", f, target_class="laptop")["verdict"] == "reshoot"
    tracks = tmp_path / "take.json"
    tracks.write_text(json.dumps({"source_video_id": "other", "tracks": []}))
    with pytest.raises(ValueError, match="Tracks belong to"):
        inspect_recording("take", f, tracks)


def test_read_tracks_from_same_legacy_application_job(tmp_path):
    base = tmp_path / "jobs/take/output"
    f = write_features(base / "features.jsonl", "take", 0.2, lambda i, t: [])
    tracks = base / "tracks.json"
    tracks.write_text(json.dumps({"tracks": [{"class": "backpack"}]}))
    assert inspect_recording("take", f, tracks)["target_tracks"]["backpack"] == "present"


def test_cli_reports_and_preserves_existing_data_on_errors(tmp_path, capsys):
    f = write_features(tmp_path / "features.jsonl", "take", 3.1)
    out = tmp_path / "qc" / "take.json"
    args = ["--source-id", "take", "--features", str(f), "--out"]
    main([*args, str(out)])
    assert "take: keep" in capsys.readouterr().out
    main([*args, str(out)])  # refresh the same report atomically
    saved = out.read_bytes()
    assert json.loads(saved)["candidates"][0]["usable_rows"] == 2
    labels = tmp_path / "labels.json"
    labels.write_text('{"reviewed":false}')
    for path in (f, labels):
        original = path.read_bytes()
        with pytest.raises(SystemExit) as err:
            main([*args, str(path)])
        assert err.value.code == 2 and path.read_bytes() == original
    write_features(f, "take", 0.2, complete=False)
    with pytest.raises(SystemExit) as err:
        main([*args, str(out)])
    assert err.value.code == 2
    assert "partial cache" in capsys.readouterr().err
    assert out.read_bytes() == saved


def reviewed_take(tmp_path, annotation, object_id=3, reviewed=True):
    path = tmp_path / "reviewed.json"
    path.write_text(json.dumps({"source_video_id": "take", "session_id": "take", "reviewed": reviewed,
                                "track_ids": {"person_01": 1, "person_02": 2, "object_01": object_id},
                                "annotations": [annotation]}))
    return path


def test_reviewed_pickup_counts_only_the_intended_track_and_history_before_contact(tmp_path):
    from tests.aa_helpers import pickup

    features = write_features(tmp_path / "f.jsonl", "take", 5.0)
    good = reviewed_take(tmp_path, pickup("take", 3.4, 3.7))
    check = inspect_recording("take", features, reviewed_labels=good)
    assert check["verdict"] == "keep"
    assert check["episode_coverage"]["episodes"][0]["usable_sample_times_s"] == [2.9, 3.0, 3.1, 3.2, 3.3]
    wrong_track = reviewed_take(tmp_path, pickup("take", 3.4, 3.7), object_id=4)
    check = inspect_recording("take", features, reviewed_labels=wrong_track)
    assert check["verdict"] == "reshoot"
    assert check["reasons"] == ["no_matching_history"]
    too_early = reviewed_take(tmp_path, pickup("take", 2.9, 3.0))
    assert inspect_recording("take", features, reviewed_labels=too_early)["verdict"] == "reshoot"


def test_handover_requires_both_actor_tracks_at_receiver_contact(tmp_path):
    from tests.aa_helpers import handover

    labels = reviewed_take(tmp_path, handover("take", 1.0, 3.2, 4.0))
    one = write_features(tmp_path / "one.jsonl", "take", 5.0, lambda i, t: [candidate(3, [2])])
    assert inspect_recording("take", one, reviewed_labels=labels)["verdict"] == "reshoot"
    both = write_features(tmp_path / "both.jsonl", "take", 5.0, lambda i, t: [candidate(3, [1, 2])])
    check = inspect_recording("take", both, reviewed_labels=labels)
    event = check["episode_coverage"]["episodes"][0]
    assert check["verdict"] == "keep"
    assert event["target_s"] == 3.2 and event["usable_sample_times_s"] == [2.9, 3.0, 3.1]


def test_reviewed_negative_reports_whole_clip_scope_and_cannot_self_confirm(tmp_path):
    from tests.aa_helpers import cancelled

    features = write_features(tmp_path / "f.jsonl", "take", 3.1)
    labels = reviewed_take(tmp_path, cancelled("take"))
    check = inspect_recording("take", features, reviewed_labels=labels)
    event = check["episode_coverage"]["episodes"][0]
    assert event["target_s"] is None and event["scope"] == "whole_recording"
    assert event["usable_sample_times_s"] == [2.9, 3.0]
    pending = reviewed_take(tmp_path, cancelled("take"), reviewed=False)
    with pytest.raises(ValueError, match="must be reviewed"):
        inspect_recording("take", features, reviewed_labels=pending)
