"""Detector + tracker integration (DIP-15, ADR-0001): YOLO via Ultralytics with ByteTrack or BoT-SORT.

Produces tracks in the same format as baseline B0 (`baseline_mog2.run`), so the motion
filter, extractor, API and evaluation treat both methods the same way:

    {"video", "method", "fps", "frames", "width", "height", "params",
     "tracks": [{"id", "class", "first_frame", "last_frame", "n_detections",
                 "frames": [...], "boxes": [[x, y, w, h], ...], "confidences": [...]}]}

Install the model dependencies first: `pip install -r requirements-ml.txt`.
Weights (`yolo11n.pt` by default) are downloaded by Ultralytics on first use; after that
analysis runs offline (NFR-03).

Usage (from the repository root):
    python src/vision/detector_tracker.py video.mp4 --out out/tracks.json
    python src/vision/detector_tracker.py video.mp4 --classes person car --tracker botsort
"""
from __future__ import annotations

import argparse
import json
import time
from collections import Counter
from contextlib import ExitStack
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Sequence

if __name__ == "__main__" and not __package__:
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.vision.frame_processing import (
    DEFAULT_MODEL, TRACKERS, FrameObservation, VideoFrames, YoloFrameProcessor,
    check_cancelled, check_complete, class_ids,
)
from src.vision.interaction_features import FeatureFrame, box_iou


class SingleObjectIdentity:
    """Reuse one track ID for a class confirmed to have one physical object per file."""

    def __init__(self, class_name: str) -> None:
        self.class_name = class_name
        self.detected_classes = (
            {"backpack", "handbag", "suitcase"} if class_name in {"backpack", "suitcase"} else {class_name}
        )
        self.track_id: int | None = None
        self.fragments: set[int] = set()
        self.ambiguous = False

    def apply(self, observation: FrameObservation) -> FrameObservation:
        candidates = [
            (i, detection) for i, detection in enumerate(observation.detections)
            if detection.class_name in self.detected_classes and detection.track_id is not None
        ]
        if not candidates:
            return observation
        if not self.ambiguous:
            leader_index, leader = max(candidates, key=lambda item: (
                self.track_id is not None and item[1].track_id == self.track_id, item[1].confidence))
            # Adjacent tracker IDs may describe the same box when the detector changes its class vote.
            self.ambiguous = any(box_iou(detection.box_xyxy, leader.box_xyxy) < 0.55
                                 for _, detection in candidates)
            if not self.ambiguous:
                if self.track_id is None:
                    self.track_id = leader.track_id
                duplicate_indices = {index for index, _ in candidates if index != leader_index}
                for _, detection in candidates:
                    assert detection.track_id is not None
                    self.fragments.add(detection.track_id)
                detections = tuple(
                    replace(detection, track_id=self.track_id, class_name=self.class_name)
                    if index == leader_index else detection
                    for index, detection in enumerate(observation.detections)
                    if index not in duplicate_indices
                )
                return replace(observation, detections=detections)
        known = [(index, detection) for index, detection in candidates if detection.track_id in self.fragments]
        if len(known) != 1:
            return observation
        index, detection = known[0]
        if detection.track_id == self.track_id and detection.class_name == self.class_name:
            return observation
        if any(i != index and other.track_id == self.track_id for i, other in enumerate(observation.detections)):
            return observation
        detections = list(observation.detections)
        detections[index] = replace(detection, track_id=self.track_id, class_name=self.class_name)
        return replace(observation, detections=tuple(detections))


@dataclass
class _Acc:
    frames: list[int] = field(default_factory=list)
    boxes: list[list[int]] = field(default_factory=list)
    confidences: list[float] = field(default_factory=list)
    classes: Counter = field(default_factory=Counter)


class TrackAccumulator:
    """Collects per-frame tracker output into whole tracks (pure Python, testable without a model)."""

    def __init__(self) -> None:
        self._tracks: dict[int, _Acc] = {}

    def consume(self, observation: FrameObservation) -> None:
        """Legacy report consumer; unresolved IDs remain in the live observation only."""
        tracked = [d for d in observation.detections if d.track_id is not None]
        self.add(observation.frame_id, [d.track_id for d in tracked],
                 [d.box_xyxy for d in tracked], [d.class_name for d in tracked],
                 [d.confidence for d in tracked])

    def add(self, frame_idx: int, ids: Sequence[int], xyxy: Sequence[Sequence[float]],
            class_names: Sequence[str], confidences: Sequence[float]) -> None:
        for tid, (x1, y1, x2, y2), name, conf in zip(ids, xyxy, class_names, confidences):
            acc = self._tracks.setdefault(int(tid), _Acc())
            if acc.frames and acc.frames[-1] == frame_idx:
                continue  # one box per track per frame
            acc.frames.append(frame_idx)
            acc.boxes.append([round(x1), round(y1), max(1, round(x2 - x1)), max(1, round(y2 - y1))])
            acc.confidences.append(round(float(conf), 3))
            acc.classes[name] += 1

    def tracks(self, min_detections: int = 1) -> list[dict[str, Any]]:
        out = []
        for tid in sorted(self._tracks):
            acc = self._tracks[tid]
            if len(acc.frames) < min_detections:
                continue
            out.append({
                "id": tid,
                "class": acc.classes.most_common(1)[0][0],  # majority vote over the track
                "first_frame": acc.frames[0],
                "last_frame": acc.frames[-1],
                "n_detections": len(acc.frames),
                "frames": list(acc.frames),
                "boxes": [list(box) for box in acc.boxes],
                "confidences": list(acc.confidences),
            })
        return out


def track_video(
    video_path: str | Path,
    model: str = DEFAULT_MODEL,
    tracker: str = "bytetrack",
    confidence: float = 0.35,
    classes: Sequence[str] | None = None,
    min_detections: int = 3,
    device: str | None = None,
    progress: Callable[[float], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
    *,
    on_observation: Callable[[FrameObservation], None] | None = None,
    source_id: str | None = None,
    on_features: Callable[[FeatureFrame], None] | None = None,
    feature_settings: dict | None = None,
    anticipation_settings: dict | None = None,
    on_forecasts: Callable[[dict], None] | None = None,
    on_processed_frame: Callable | None = None,
    model_root=None,
    single_object_class: str | None = None,
) -> dict[str, Any]:
    """Adapt sequential observations to the existing whole-video report.

    on_observation runs synchronously before reading the next frame. It sees all
    current detections, including stationary/short/unassociated ones. Only the
    report consumer applies min_detections; motion filtering happens later.
    """
    if tracker not in TRACKERS:
        raise ValueError(f"tracker must be one of {sorted(TRACKERS)}")
    if min_detections < 1:
        raise ValueError("min_detections must be >= 1")
    check_cancelled(should_stop)
    from src.vision.anticipation import ForecastSession

    anticipator = ForecastSession.from_settings(
        {"features": feature_settings or {}, "anticipation": anticipation_settings or {},
         "model": model, "confidence": confidence, "tracker": tracker}, model_root)
    forecast_frames = 0
    acc = TrackAccumulator()
    identity = SingleObjectIdentity(single_object_class) if single_object_class else None
    frame_count = width = height = 0
    started = time.perf_counter()
    with VideoFrames(video_path) as frames:
        frame = frames.read()
        if frame is None:
            check_cancelled(should_stop)
            raise ValueError(f"No frames could be decoded from: {video_path}")
        check_cancelled(should_stop)
        feature_processor = None
        if on_features is not None or anticipator is not None:
            from src.vision.pose_features import PoseFeatureProcessor, feature_options

            config, _, _ = feature_options(feature_settings)
            selected = {c.lower() for c in classes} if classes is not None else None
            if selected is not None and ("person" not in selected or not selected.intersection(config.target_classes)):
                raise ValueError("Features require person and at least one selected target class")
            feature_processor = PoseFeatureProcessor(feature_settings, device)
        processor = YoloFrameProcessor(source_id if source_id is not None else str(video_path),
                                       model, tracker, confidence, classes, device)
        while frame is not None:
            frame_forecasts = []
            check_cancelled(should_stop)
            processing_started = time.perf_counter()
            observation = processor.process(frame.image, frame_id=frame.frame_id,
                                            timestamp_s=frame.timestamp_s,
                                            timestamp_source=frame.timestamp_source)
            if identity is not None:
                observation = identity.apply(observation)
            check_cancelled(should_stop)
            acc.consume(observation)
            if on_observation is not None:
                on_observation(observation)
            check_cancelled(should_stop)
            if feature_processor is not None:
                features = feature_processor.process(frame.image, observation)
                check_cancelled(should_stop)
                if features is not None:
                    if on_features is not None:
                        on_features(features)
                    if anticipator is not None:
                        forecast = anticipator.process(features, feature_processor.extractor,
                                                       processing_started=processing_started)
                        check_cancelled(should_stop)
                        if on_forecasts is not None:
                            on_forecasts(forecast)
                        forecast_frames += 1
                        frame_forecasts = forecast["forecasts"]
            check_cancelled(should_stop)
            if on_processed_frame is not None:
                on_processed_frame(frame.image, observation, frame_forecasts)
            frame_count += 1
            width, height = observation.width, observation.height
            if progress is not None and frames.total and frame_count % 10 == 0:
                progress(min(frame_count / frames.total, 0.99))
            check_cancelled(should_stop)
            frame = frames.read()
        fps = frames.fps
        frames_declared = frames.total or None  # CAP_PROP_FRAME_COUNT; None when unknown
    check_complete(frame_count, frames_declared)  # DIP-80: never report results for a truncated file
    elapsed = time.perf_counter() - started
    check_cancelled(should_stop)
    if progress is not None:
        progress(1.0)
    result = {
        "video": str(video_path),
        "method": f"yolo+{tracker}",
        "fps": fps,
        "frames": frame_count,
        "frames_decoded": frame_count,
        "frames_declared": frames_declared,
        "width": int(width),
        "height": int(height),
        "processing_fps": round(frame_count / elapsed, 2) if elapsed else None,
        "params": {"model": Path(model).name, "tracker": tracker, "confidence": confidence,
                   "classes": list(classes) if classes else None, "min_detections": min_detections},
        "tracks": acc.tracks(min_detections),
    }
    if identity is not None:
        for track in result["tracks"]:
            if track["id"] == identity.track_id and track["class"] == identity.class_name:
                track["display_label"] = f"{identity.class_name.capitalize()} 1"
                break
    if anticipator is not None:
        result["anticipation"] = {"model_version": anticipator.loaded.manifest.model_version,
                                  "weights_sha256": anticipator.loaded.manifest.weights_sha256,
                                  "forecast_frames": forecast_frames, "device": anticipator.loaded.device}
    return result


def summarize(result: dict[str, Any]) -> dict[str, Any]:
    tracks = result["tracks"]
    lengths = sorted(t["n_detections"] for t in tracks)
    return {
        "video": Path(result["video"]).name,
        "method": result["method"],
        "frames": result["frames"],
        "resolution": f"{result['width']}x{result['height']}",
        "processing_fps": result.get("processing_fps"),
        "tracks": len(tracks),
        "tracks_by_class": dict(Counter(t["class"] for t in tracks)),
        "median_track_length_frames": lengths[len(lengths) // 2] if lengths else 0,
        "params": result["params"],
    }


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="YOLO + ByteTrack/BoT-SORT tracking of a video file")
    ap.add_argument("video")
    ap.add_argument("--out", default="out/tracks.json")
    ap.add_argument("--summary", default=None, help="also write a short summary JSON here")
    ap.add_argument("--observations", default=None, help="write causal per-frame observations as JSONL")
    ap.add_argument("--features-out", default=None, help="write pose/interaction feature cache as JSONL (DIP-52)")
    ap.add_argument("--pose-model", default="yolo11n-pose.pt")
    ap.add_argument("--feature-hz", type=float, default=10.0)
    ap.add_argument("--history-seconds", type=float, default=3.0)
    ap.add_argument("--source-id", default=None, help="stable source/session ID shared by offline and online runs")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--tracker", choices=sorted(TRACKERS), default="bytetrack")
    ap.add_argument("--confidence", type=float, default=0.35)
    ap.add_argument("--classes", nargs="*", default=None)
    ap.add_argument("--device", default=None, help="e.g. cpu, 0, mps")
    args = ap.parse_args(argv)

    with ExitStack() as stack:
        on_observation = None
        on_features = None
        feature_settings = {"pose_model": args.pose_model, "sample_hz": args.feature_hz,
                            "history_s": args.history_seconds}
        if args.features_out:
            from src.vision.pose_features import FeatureJSONLWriter

            writer = stack.enter_context(FeatureJSONLWriter(args.features_out, feature_settings, args.device))
            on_features = writer.write
        if args.observations:
            path = Path(args.observations)
            path.parent.mkdir(parents=True, exist_ok=True)
            sink = stack.enter_context(path.open("w", encoding="utf-8"))
            on_observation = lambda obs: sink.write(json.dumps(obs.to_dict(), ensure_ascii=False) + "\n")
        result = track_video(args.video, args.model, args.tracker, args.confidence, args.classes,
                             device=args.device, on_observation=on_observation, source_id=args.source_id,
                             on_features=on_features, feature_settings=feature_settings)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2))
    summary = summarize(result)
    if args.summary:
        Path(args.summary).parent.mkdir(parents=True, exist_ok=True)
        Path(args.summary).write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
