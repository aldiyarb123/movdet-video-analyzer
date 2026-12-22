"""Latest-frame capture and the shared detector/features boundary (DIP-56)."""
from __future__ import annotations

import queue
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone

import cv2
import numpy as np

from src.vision.frame_processing import YoloFrameProcessor
from src.vision.pose_features import PoseFeatureProcessor
from src.vision.anticipation import ForecastSession


def put_latest(target, item) -> int:
    """Replace an old queue item; never wait for an inference/client backlog."""
    dropped = 0
    for _ in range(3):
        try:
            target.put_nowait(item)
            return dropped
        except queue.Full:
            try:
                # A multiprocessing queue's feeder can lag its size semaphore.
                target.get(timeout=0.005)
                dropped += 1
            except queue.Empty:
                continue
    return dropped + 1  # the new item also could not be enqueued


def open_capture(source, options):
    if source.kind == "rtsp":
        cap = cv2.VideoCapture(source.url, cv2.CAP_FFMPEG, [
            cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, int(options["open_timeout_s"] * 1000),
            cv2.CAP_PROP_READ_TIMEOUT_MSEC, int(options["read_timeout_s"] * 1000),
        ])
    else:
        backend = cv2.CAP_AVFOUNDATION if sys.platform == "darwin" else cv2.CAP_ANY
        cap = cv2.VideoCapture(source.device, backend)
    if cap.isOpened():
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)  # best effort; backend support varies
        if source.kind == "webcam":
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, options["capture_width"])
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, options["capture_height"])
    return cap


@dataclass(frozen=True)
class CapturedFrame:
    image: np.ndarray
    frame_id: int
    connection_id: int
    timestamp_s: float
    captured_monotonic: float
    captured_at: str
    capture_epoch: int


class CaptureLoop:
    """One capture thread, one queued image, reconnects and a single session clock."""

    def __init__(self, source, options, stop, notify, factory=open_capture):
        self.source, self.options, self.stop, self.notify, self.factory = source, options, stop, notify, factory
        self.frames = queue.Queue(maxsize=1)
        self.lock = threading.RLock()
        self.started = time.monotonic()
        self.connection_id = 0
        self.epoch = 0
        self.connected = False
        self.captured = self.dropped = self.failures = self.reconnects = 0

    def counters(self):
        with self.lock:
            elapsed = max(time.monotonic() - self.started, 1e-9)
            return {"captured_frames": self.captured, "dropped_capture_frames": self.dropped,
                    "read_failures": self.failures, "reconnects": self.reconnects,
                    "capture_fps": self.captured / elapsed}

    def valid_connection(self, connection_id, epoch):
        with self.lock:
            return self.connected and connection_id == self.connection_id and epoch == self.epoch

    def run(self):
        delay = self.options["reconnect_min_s"]
        attempted = False
        while not self.stop.is_set():
            cap = None
            with self.lock:
                self.connected = False
                self.epoch += 1
                if attempted:
                    self.reconnects += 1
            self.notify("reconnecting" if attempted else "connecting", None)
            attempted = True
            try:
                cap = self.factory(self.source, self.options)
                if not cap.isOpened():
                    raise RuntimeError()
                with self.lock:
                    self.connection_id += 1
                    self.connected = True
                    self.epoch += 1
                self.notify("connecting", None)
                while not self.stop.is_set():
                    ok, image = cap.read()
                    received = time.monotonic()
                    if not ok or image is None:
                        raise RuntimeError()
                    if (not isinstance(image, np.ndarray) or image.dtype != np.uint8 or image.ndim != 3
                            or image.shape[2] != 3 or min(image.shape[:2]) <= 0
                            or image.shape[0] * image.shape[1] > 3840 * 2160):
                        raise ValueError()
                    with self.lock:
                        frame_id = self.captured
                        self.captured += 1
                        connection = self.connection_id
                        epoch = self.epoch
                    frame = CapturedFrame(image.copy(), frame_id, connection, received - self.started,
                                          received, datetime.now(timezone.utc).isoformat(), epoch)
                    dropped = put_latest(self.frames, frame)
                    with self.lock:
                        self.dropped += dropped
                    delay = self.options["reconnect_min_s"]
            except Exception:
                with self.lock:
                    self.connected = False
                    self.epoch += 1
                    self.failures += 1
                while True:
                    try:
                        self.frames.get_nowait()
                    except queue.Empty:
                        break
                if not self.stop.is_set():
                    self.notify("reconnecting", "source_unavailable")
            finally:
                with self.lock:
                    self.connected = False
                if cap is not None:
                    cap.release()
            if self.stop.wait(delay):
                break
            delay = min(max(self.options["reconnect_max_s"], self.options["reconnect_min_s"]), delay * 2)


class CameraPipeline:
    """The exact DIP-49 detector and optional DIP-52 extractor used by file jobs."""

    def __init__(self, source_id: str, options: dict):
        settings = options["settings"]
        if settings["backend"] != "yolo":
            raise ValueError("Live object observations require backend=yolo")
        # "_" options are internal (never accepted from the API); DIP-79 diagnostic benchmarks only.
        self.anticipator = ForecastSession.from_settings(settings, options.get("_anticipation_model_root"),
                                                         allow_test_fixture=bool(options.get("_allow_test_fixture")))
        self.detector = YoloFrameProcessor(source_id, tracker=settings["tracker"],
                                           confidence=settings["confidence"], classes=settings["classes"],
                                           device=options["device"])
        self.features = (PoseFeatureProcessor(settings["features"], options["device"])
                         if settings.get("features", {}).get("enabled") else None)

    def process(self, frame: CapturedFrame):
        processing_started = time.perf_counter()
        observation = self.detector.process(frame.image, frame_id=frame.frame_id,
                                             timestamp_s=frame.timestamp_s,
                                             timestamp_source="capture_monotonic")
        detected = time.perf_counter()
        features = self.features.process(frame.image, observation) if self.features is not None else None
        featured = time.perf_counter()
        data = observation.to_dict()
        data["poses"] = [p.to_dict() for p in features.poses] if features is not None else []
        data["interactions"] = ([{**c.key.to_dict(), "object_class": c.object_class,
                                  "data_quality": list(c.data_quality), "ready": c.ready,
                                  "history_count": c.history_count} for c in features.candidates]
                                if features is not None else [])
        data["feature_sampled"] = features is not None
        data["data_quality"] = list(features.data_quality) if features is not None else []
        data["forecasts"] = []
        data["anticipation"] = {"state": "disabled" if self.anticipator is None else "not_sampled"}
        if self.anticipator is not None and features is not None:
            result = self.anticipator.process(features, self.features.extractor,
                                               processing_started=processing_started,
                                               observed_monotonic=frame.captured_monotonic)
            data["forecasts"] = result["forecasts"]
            data["anticipation"] = {k: v for k, v in result.items() if k != "forecasts"}
        # DIP-79: cheap per-stage wall times; forecast_ms is null when no forecast ran on this frame.
        done = time.perf_counter()
        data["stage_ms"] = {"detect_track_ms": (detected - processing_started) * 1000,
                            "pose_features_ms": (featured - detected) * 1000,
                            "forecast_ms": ((done - featured) * 1000
                                            if self.anticipator is not None and features is not None else None)}
        return data
