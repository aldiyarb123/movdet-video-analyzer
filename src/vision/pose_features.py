"""Single-frame YOLO11 pose adapter and streaming feature export (DIP-52)."""
from __future__ import annotations

import json
import math
from dataclasses import fields
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

import numpy as np

from src.vision.frame_processing import FrameObservation
from src.vision.interaction_features import (
    FEATURE_NAMES, KEYPOINT_NAMES, SCHEMA_VERSION, FeatureConfig, FeatureFrame,
    InteractionFeatureExtractor, Keypoint, PoseDetection,
)

DEFAULT_POSE_MODEL = "yolo11n-pose.pt"


def feature_options(settings: dict | None = None):
    options = dict(settings or {})
    options.pop("enabled", None)
    model = options.pop("pose_model", DEFAULT_POSE_MODEL)
    confidence = options.pop("pose_confidence", 0.25)
    if not math.isfinite(confidence) or not 0 < confidence <= 1:
        raise ValueError("pose_confidence must be in (0, 1]")
    unknown = set(options) - {f.name for f in fields(FeatureConfig)}
    if unknown:
        raise ValueError(f"Unknown feature settings: {sorted(unknown)}")
    return FeatureConfig(**options), model, confidence


def feature_metadata(settings: dict | None = None, device: str | None = None) -> dict:
    config, model, confidence = feature_options(settings)
    try:
        package_version = version("ultralytics")
    except PackageNotFoundError:
        package_version = None
    return {"record_type": "schema", "schema_version": SCHEMA_VERSION,
            "feature_names": list(FEATURE_NAMES), "keypoint_names": list(KEYPOINT_NAMES),
            "config": config.to_dict(), "pose_model": str(model), "pose_confidence": confidence,
            "ultralytics_version": package_version, "device": device or "auto",
            "actor_order": "ascending current tracker ID; roles are not inferred",
            "handover_target": "receiver_first_contact_during_confirmed_transfer",
            "normalization": "geometry only; fit learned normalization on the training split"}


class YoloPoseEstimator:
    def __init__(self, model=DEFAULT_POSE_MODEL, confidence=0.25, device=None, max_detections=128):
        from ultralytics import YOLO

        self._model = YOLO(model)
        if self._model.task != "pose":
            raise ValueError("Feature extraction requires COCO-17 pose weights, e.g. yolo11n-pose.pt")
        self.confidence, self.device, self.max_detections = confidence, device, max_detections

    def process(self, image: np.ndarray) -> tuple[PoseDetection, ...]:
        result = self._model.predict(source=image, stream=False, conf=self.confidence,
                                     device=self.device, max_det=self.max_detections, verbose=False)[0]
        boxes, keypoints = result.boxes, result.keypoints
        if boxes is None or len(boxes) == 0:
            return ()
        if keypoints is None or keypoints.conf is None:
            raise ValueError("Pose output must include COCO-17 coordinates and confidence")
        xy, confidence = keypoints.xy.tolist(), keypoints.conf.tolist()
        if len(xy) != len(boxes) or len(confidence) != len(boxes):
            raise ValueError("Pose box/keypoint counts disagree")
        output = []
        for box, points, scores in zip(boxes.xyxy.tolist(), xy, confidence, strict=True):
            if len(points) != 17 or len(scores) != 17:
                raise ValueError("Expected the 17 COCO keypoints")
            output.append(PoseDetection(tuple(float(v) for v in box),
                                       tuple(Keypoint(float(p[0]), float(p[1]), float(c))
                                             for p, c in zip(points, scores, strict=True))))
        return tuple(output)


class PoseFeatureProcessor:
    """The same image + observation boundary for files, cameras and training caches."""

    def __init__(self, settings: dict | None = None, device: str | None = None):
        config, model, confidence = feature_options(settings)
        self.extractor = InteractionFeatureExtractor(config)
        self.estimator = YoloPoseEstimator(model, confidence, device, config.max_tracks)

    def process(self, image: np.ndarray, observation: FrameObservation) -> FeatureFrame | None:
        if (not isinstance(image, np.ndarray) or image.dtype != np.uint8 or image.ndim != 3
                or image.shape != (observation.height, observation.width, 3)):
            raise ValueError("Pose image must be the observation's original uint8 BGR frame")
        # Validate chronology before advancing the model or the sampling state.
        self.extractor._validate(observation, ())
        poses = self.estimator.process(image) if self.extractor.wants_sample(observation.timestamp_s) else ()
        return self.extractor.update(observation, poses)


class FeatureJSONLWriter:
    """A cache is complete only if its final end record says complete=true."""

    def __init__(self, path: str | Path, settings: dict | None = None, device=None):
        self.path = Path(path)
        self.metadata = feature_metadata(settings, device)
        self._sink = None
        self.frames = 0

    def _write(self, data):
        self._sink.write(json.dumps(data, ensure_ascii=False, allow_nan=False) + "\n")

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._sink = self.path.open("w", encoding="utf-8")
        try:
            self._write(self.metadata)
        except Exception:
            self._sink.close()
            self._sink = None
            raise
        return self

    def write(self, frame: FeatureFrame):
        if self._sink is None:
            raise RuntimeError("Use FeatureJSONLWriter inside a with block")
        self._write(frame.to_dict())
        self.frames += 1

    def __exit__(self, exc_type, *_):
        if self._sink is not None:
            try:
                if exc_type is None:
                    self._write({"record_type": "end", "complete": True, "feature_frames": self.frames})
            finally:
                self._sink.close()
                self._sink = None
