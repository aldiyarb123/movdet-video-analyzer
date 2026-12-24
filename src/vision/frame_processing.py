"""Causal, single-stream frame processing (DIP-49).

The processor sees one BGR image and its timestamp at a time. It never receives a
completed track, a motion classification, or the remaining video. Create a new
processor for every file/camera session; its tracker state belongs to that stream.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

import cv2
import numpy as np

TRACKERS = {"bytetrack": "bytetrack.yaml", "botsort": "botsort.yaml"}
DEFAULT_MODEL = "yolo11n.pt"


class ProcessingCancelled(Exception):
    """Processing stopped cooperatively; this is not a decoder/model failure."""


class InputVideoTruncated(ValueError):
    """DIP-80: the decoder stopped well before the container's declared frame count."""

    def __init__(self, frames_decoded: int, frames_declared: int):
        self.frames_decoded, self.frames_declared = frames_decoded, frames_declared
        super().__init__(f"Input video is truncated or corrupt: decoded {frames_decoded} of {frames_declared} frames")


def check_complete(frames_decoded: int, frames_declared: int | None) -> None:
    """Fail when N < M - max(5, 5% of M). The tolerance covers inexact container frame counts
    (variable-frame-rate phone MOV/MP4). An unknown count (None/0) is never treated as truncation."""
    if frames_declared and frames_decoded < frames_declared - max(5, 0.05 * frames_declared):
        raise InputVideoTruncated(frames_decoded, frames_declared)


def check_cancelled(should_stop: Callable[[], bool] | None) -> None:
    if should_stop is not None and should_stop():
        raise ProcessingCancelled()


def class_ids(names: dict[int, str], wanted: Iterable[str] | None) -> list[int] | None:
    """Resolve selected classes without depending on any future detections."""
    requested = list(wanted) if wanted is not None else []
    if not requested:
        return None
    lookup = {v.lower(): k for k, v in names.items()}
    unknown = [w for w in requested if w.lower() not in lookup]
    if unknown:
        raise ValueError(f"Unknown classes for this model: {', '.join(unknown)}")
    return sorted({lookup[w.lower()] for w in requested})


@dataclass(frozen=True)
class ObjectObservation:
    track_id: int | None
    class_name: str
    confidence: float
    box_xyxy: tuple[float, float, float, float]


@dataclass(frozen=True)
class FrameObservation:
    source_id: str
    frame_id: int
    timestamp_s: float
    timestamp_source: str
    width: int
    height: int
    detections: tuple[ObjectObservation, ...]

    def to_dict(self) -> dict[str, Any]:
        """A JSON-ready snapshot; no references to mutable model output or tracks."""
        return {
            "source_id": self.source_id,
            "frame_id": self.frame_id,
            "timestamp_s": self.timestamp_s,
            "timestamp_source": self.timestamp_source,
            "width": self.width,
            "height": self.height,
            "detections": [
                {"track_id": d.track_id, "class": d.class_name,
                 "confidence": d.confidence, "box_xyxy": list(d.box_xyxy)}
                for d in self.detections
            ],
        }


@dataclass(frozen=True)
class VideoFrame:
    image: np.ndarray
    frame_id: int
    timestamp_s: float
    timestamp_source: str


class VideoFrames:
    """Read a file sequentially and release its decoder even on cancellation/error.

    Prefer the current frame's presentation timestamp. When the decoder does not
    provide increasing PTS, use frame_id / FPS and label that approximation. Fail
    explicitly if neither clock is usable, rather than inventing a frame rate.
    """

    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        self._cap = None
        self.fps = 0.0
        self.total = 0
        self._frame_id = 0
        self._last_timestamp = -1.0

    def __enter__(self) -> VideoFrames:
        cap = cv2.VideoCapture(self.path)
        self._cap = cap
        try:
            if not cap.isOpened():
                raise ValueError(f"Cannot open video: {self.path}")
            fps = float(cap.get(cv2.CAP_PROP_FPS))
            total = float(cap.get(cv2.CAP_PROP_FRAME_COUNT))
            self.fps = fps if math.isfinite(fps) and fps > 0 else 0.0
            self.total = int(total) if math.isfinite(total) and total > 0 else 0
            return self
        except Exception:
            self.__exit__(None, None, None)
            raise

    def __exit__(self, *_: Any) -> None:
        if self._cap is not None:
            self._cap.release()
            self._cap = None

    def read(self) -> VideoFrame | None:
        if self._cap is None:
            raise RuntimeError("Use VideoFrames inside a with block.")
        ok, image = self._cap.read()
        if not ok or image is None:
            return None
        timestamp = float(self._cap.get(cv2.CAP_PROP_POS_MSEC)) / 1000.0
        timestamp_source = "pts"
        if not math.isfinite(timestamp) or timestamp < 0 or timestamp <= self._last_timestamp:
            timestamp = self._frame_id / self.fps if self.fps else float("nan")
            timestamp_source = "fps"
        if not math.isfinite(timestamp) or timestamp < 0 or timestamp <= self._last_timestamp:
            raise ValueError(f"Cannot determine an increasing frame timestamp for: {self.path}")
        frame = VideoFrame(image, self._frame_id, timestamp, timestamp_source)
        self._frame_id += 1
        self._last_timestamp = timestamp
        return frame


class YoloFrameProcessor:
    """One YOLO/tracker instance for consecutive frames of a single source.

    Cameras call process() with an increasing frame ID and capture-time clock.
    The file adapter below uses exactly the same method. There is no track-length
    or motion filter here: stationary and not-yet-associated detections survive.
    """

    def __init__(
        self,
        source_id: str,
        model: str = DEFAULT_MODEL,
        tracker: str = "bytetrack",
        confidence: float = 0.35,
        classes: Sequence[str] | None = None,
        device: str | None = None,
    ) -> None:
        if tracker not in TRACKERS:
            raise ValueError(f"tracker must be one of {sorted(TRACKERS)}")
        if not source_id:
            raise ValueError("source_id must not be empty")
        if not math.isfinite(confidence) or not 0 <= confidence <= 1:
            raise ValueError("confidence must be between 0 and 1")
        from ultralytics import YOLO  # optional, also permits tests without PyTorch

        self._yolo = YOLO(model)
        self._classes = class_ids(self._yolo.names, classes)
        self._source_id = source_id
        self._tracker = TRACKERS[tracker]
        self._confidence = confidence
        self._device = device
        self._last_frame_id = -1
        self._last_timestamp = -1.0

    def process(
        self,
        image: np.ndarray,
        *,
        frame_id: int,
        timestamp_s: float,
        timestamp_source: str = "provided",
    ) -> FrameObservation:
        if not isinstance(frame_id, int) or isinstance(frame_id, bool) or frame_id <= self._last_frame_id:
            raise ValueError("frame_id must be a non-negative, strictly increasing integer")
        if not math.isfinite(timestamp_s) or timestamp_s < 0 or timestamp_s <= self._last_timestamp:
            raise ValueError("timestamp_s must be finite, non-negative and strictly increasing")
        if (not isinstance(image, np.ndarray) or image.ndim != 3 or image.shape[2] != 3
                or min(image.shape[:2]) == 0 or image.dtype != np.uint8):
            raise ValueError("Expected a non-empty uint8 BGR image with three channels")
        result = self._yolo.track(
            source=image, stream=False, persist=True, tracker=self._tracker,
            conf=self._confidence, classes=self._classes, device=self._device, verbose=False,
        )[0]
        boxes = result.boxes
        detections = []
        if boxes is not None and len(boxes):
            ids = boxes.id.tolist() if boxes.id is not None else [None] * len(boxes)
            for tid, box, cls, conf in zip(ids, boxes.xyxy.tolist(), boxes.cls.tolist(),
                                           boxes.conf.tolist(), strict=True):
                detections.append(ObjectObservation(
                    track_id=int(tid) if tid is not None else None,
                    class_name=result.names[int(cls)], confidence=float(conf),
                    box_xyxy=tuple(float(value) for value in box),
                ))
        height, width = image.shape[:2]
        observation = FrameObservation(self._source_id, frame_id, float(timestamp_s),
                                       timestamp_source, width, height, tuple(detections))
        self._last_frame_id, self._last_timestamp = frame_id, timestamp_s
        return observation
