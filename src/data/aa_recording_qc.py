"""Check a recording's extracted interaction histories before annotation or training."""

from __future__ import annotations

import argparse
import json
import math
import os
from collections import Counter, deque
from pathlib import Path
from tempfile import NamedTemporaryFile

from src.data.aa_features import cached_history_issue, read_feature_cache
from src.data.aa_labels import ValidationReport, parse_label_file
from src.vision.interaction_features import FeatureConfig


def target_tracks(path, source_id, classes):
    """Track reports contain associated IDs and majority-vote classes, not every detection."""
    statuses = dict.fromkeys(classes, "unknown")
    if path is None:
        return statuses
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Expected a track report object")
    source = data.get("source_video_id")
    if source is None:
        # Both prep and uploaded-job exports predate the embedded source ID.
        if path.name == "tracks.json" and path.parent.name == "output" and path.parent.parent.parent.name == "jobs":
            source = path.parents[1].name
        else:
            source = path.stem
    if source != source_id:
        raise ValueError(f"Tracks belong to {source!r}, expected {source_id!r}")
    rows = data["tracks"]
    if not isinstance(rows, list) or not all(isinstance(track, dict) for track in rows):
        raise ValueError("Expected tracks to be a list of objects")
    labels = {track.get("class") for track in rows}
    classes_known = all(isinstance(name, str) and name.strip().lower() not in {"", "unknown", "object"}
                        for name in labels)
    params = data.get("params", {})
    if not isinstance(params, dict):
        raise ValueError("Expected track parameters to be an object")
    selected = params.get("classes")
    if selected is not None and not isinstance(selected, list):
        raise ValueError("Expected the selected track classes to be a list or null")
    for label in classes:
        if label in labels:
            statuses[label] = "present"
        elif (classes_known and params.get("min_detections") == 1
              and "classes" in params and (selected is None or label in selected)):
            statuses[label] = "absent_from_tracks"
    return statuses


def extend_interval(intervals, time_s, frame_id, contiguous, max_gap_s):
    if not contiguous or not intervals or time_s - intervals[-1]["end_s"] > max_gap_s:
        intervals.append({"start_s": time_s, "first_frame": frame_id, "ready_rows": 0})
    interval = intervals[-1]
    interval.update(end_s=time_s, last_frame=frame_id, ready_rows=interval["ready_rows"] + 1)


def inspect_labelled_episodes(label_path, source_id, usable_times, horizon_s):
    data = json.loads(Path(label_path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("source_video_id") != source_id:
        raise ValueError("Reviewed label file must belong to this source video")
    if data.get("reviewed") is not True:
        raise ValueError("The label file must be reviewed before checking its episode coverage")
    validation = ValidationReport()
    events = parse_label_file(data, validation, source_id)
    if not validation.ok or events is None:
        raise ValueError("; ".join(validation.errors))
    if not events:
        raise ValueError("The reviewed label file has no annotated episodes")
    results = []
    for index, (event, annotation) in enumerate(zip(events, data["annotations"], strict=True), 1):
        target = event.target_time
        times = {
            t for (obj, people, label), samples in usable_times.items()
            if obj == event.object_track and label == annotation["object_category"]
            and event.person_tracks.issubset(people)
            for t in samples
            if target is None or (t < target <= t + horizon_s + 1e-9)
        }
        if not event.confirmed or event.outcome == "ambiguous":
            status = "review_required"
        elif not times:
            status = "no_matching_history"
        else:
            status = "covered"
        results.append({
            "index": index, "action": event.action, "status": status, "object_id": event.object_track,
            "person_ids": sorted(event.person_tracks), "target_s": target,
            "usable_sample_times_s": sorted(times),
            "scope": "whole_recording" if target is None else "before_target_contact",
        })
    return results


def inspect_recording(source_id, features_path, tracks_path=None, target_class=None, *,
                      reviewed_labels=None, horizon_s=1.0):
    cache = read_feature_cache(Path(features_path), source_id)
    config = FeatureConfig(**cache.schema["config"])
    if target_class and target_class not in config.target_classes:
        raise ValueError(f"Target class {target_class!r} is outside this feature configuration")
    if reviewed_labels is not None and (not math.isfinite(horizon_s) or horizon_s <= 0):
        raise ValueError("The episode check needs a finite positive horizon")
    classes = (target_class,) if target_class else config.target_classes
    statuses = target_tracks(Path(tracks_path) if tracks_path is not None else None, source_id, classes)
    candidates = {}
    histories = {}
    steps, max_span = cache.steps, cache.max_window_span_s
    last_ready = {}
    last_usable = {}
    usable_times = {}
    frame_flags = Counter()
    previous_bucket = None
    origin = float(cache.frames[0]["timestamp_s"]) if cache.frames else 0
    for index, frame in enumerate(cache.frames):
        time_s = float(frame["timestamp_s"])
        if not math.isfinite(time_s) or time_s < 0:
            raise ValueError("Frame timestamps must be finite and non-negative")
        bucket = math.floor((time_s - origin) * config.sample_hz + 1e-7)
        frame_flags.update(set(frame.get("data_quality", [])))
        seen = set()
        for row in frame["candidates"]:
            label = row["object_class"]
            if label not in classes:
                continue
            key = (row["object_id"], tuple(row["person_ids"]), label)
            if key in seen or type(row["ready"]) is not bool:
                raise ValueError(f"Duplicate candidate or invalid readiness in frame {frame['frame_id']}")
            seen.add(key)
            if key not in candidates:
                candidates[key] = {
                    "object_id": key[0], "person_ids": list(key[1]), "object_class": label,
                    "sampled_rows": 0, "ready_rows": 0, "usable_rows": 0, "quality_flags": Counter(),
                    "cached_history_issues": Counter(), "ready_intervals": [], "usable_intervals": [],
                }
                histories[key] = deque(maxlen=steps)
            history = histories[key]
            history.append((frame, row))
            item = candidates[key]
            item["sampled_rows"] += 1
            item["quality_flags"].update(set(row["data_quality"]))
            if not row["ready"]:
                continue
            item["ready_rows"] += 1
            adjacent_bucket = previous_bucket is not None and bucket == previous_bucket + 1
            extend_interval(item["ready_intervals"], time_s, frame["frame_id"],
                            adjacent_bucket and last_ready.get(key) == index - 1, config.max_gap_s)
            last_ready[key] = index
            issue = cached_history_issue(history, steps, max_span)
            if issue:
                item["cached_history_issues"][issue] += 1
                continue
            item["usable_rows"] += 1
            if reviewed_labels is not None:
                usable_times.setdefault(key, []).append(time_s)
            extend_interval(item["usable_intervals"], time_s, frame["frame_id"],
                            adjacent_bucket and last_usable.get(key) == index - 1, config.max_gap_s)
            last_usable[key] = index
        previous_bucket = bucket

    all_candidates = [candidates[key] for key in sorted(candidates)]
    has_history = any(item["usable_rows"] for item in all_candidates)
    if has_history:
        reasons = ["usable_candidate_history"]
    elif all_candidates:
        flags = {flag for item in all_candidates for flag in item["quality_flags"]}
        history_issues = {issue for item in all_candidates for issue in item["cached_history_issues"]}
        reasons = ["no_ready_history", *sorted(flags | history_issues)]
    elif not cache.frames:
        reasons = ["no_sampled_frames"]
    elif "present" in statuses.values():
        reasons = ["target_tracked_without_candidate"]
    elif all(value == "absent_from_tracks" for value in statuses.values()):
        reasons = ["no_target_track"]
    else:
        reasons = ["no_candidate", "target_track_unknown"]
    report = {"schema_version": "recording-qc-v1", "source_video_id": source_id,
              "verdict": "keep" if has_history else "reshoot", "reasons": reasons,
              "sampled_frames": len(cache.frames), "frame_quality_flags": frame_flags,
              "target_tracks": statuses, "candidates": all_candidates}
    if reviewed_labels is not None:
        episodes = inspect_labelled_episodes(reviewed_labels, source_id, usable_times, horizon_s)
        covered = all(episode["status"] == "covered" for episode in episodes)
        report["episode_coverage"] = {"horizon_s": horizon_s, "episodes": episodes}
        report["verdict"] = "keep" if covered else "reshoot"
        if not covered:
            report["reasons"] = (([] if has_history else reasons) + sorted({
                episode["status"] for episode in episodes if episode["status"] != "covered"
            }))
    return report


def write_report(path, report):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as tmp:
        try:
            json.dump(report, tmp, indent=2, allow_nan=False)
            tmp.write("\n")
            tmp.close()
            try:
                # Another source may publish to this path between validation and writing.
                os.link(tmp.name, path)
            except FileExistsError:
                existing = json.loads(path.read_text(encoding="utf-8"))
                if (not isinstance(existing, dict) or existing.get("schema_version") != report["schema_version"]
                        or existing.get("source_video_id") != report["source_video_id"]):
                    raise ValueError(f"Refusing to replace an unrelated output: {path}") from None
                os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-id", required=True)
    parser.add_argument("--features", type=Path, required=True, help="DIP-52 features JSONL for this original")
    parser.add_argument("--tracks", type=Path, help="optional track report from the same extraction")
    parser.add_argument("--target-class", help="only assess candidates for the intended object class")
    parser.add_argument("--reviewed-labels", type=Path, help="optional reviewed labels bound to the extracted track IDs")
    parser.add_argument("--horizon-s", type=float, default=1.0, help="contact forecast horizon in seconds")
    parser.add_argument("--out", required=True, type=Path, help="private JSON report path")
    args = parser.parse_args(argv)
    try:
        if args.out.resolve() in {p.resolve() for p in (args.features, args.tracks, args.reviewed_labels) if p is not None}:
            raise ValueError("Choose a separate report path to preserve the inputs")
        report = inspect_recording(args.source_id, args.features, args.tracks, args.target_class,
                                   reviewed_labels=args.reviewed_labels, horizon_s=args.horizon_s)
        write_report(args.out, report)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError) as exc:
        parser.exit(2, f"Recording quality check failed: {exc}\n")
    print(f"{args.source_id}: {report['verdict']} ({', '.join(report['reasons'])}) -> {args.out}")


if __name__ == "__main__":
    main()
