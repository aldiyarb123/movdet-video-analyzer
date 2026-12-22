"""One isolated live worker, bounded queues, lifecycle and metrics (DIP-56).

The worker is separate from finite JobManager jobs. Native capture runs in its own
thread inside that process; a blocked driver can be terminated without wedging the
API. RTSP credentials stay in the private registry and are never serialized publicly.
"""
from __future__ import annotations

import base64
import multiprocessing as mp
import os
import queue
import threading
import time
import uuid
from collections import deque
from datetime import datetime, timezone

import cv2

from src.vision.live_capture import CameraPipeline, CaptureLoop, put_latest

from .camera_models import CameraMetrics, CameraSource, CameraStart, CameraStatus
from .model_registry import resolve_settings, resolved_model
from src.vision.anticipation import preflight
from src.vision.anticipation_artifact import ArtifactError
from src.vision.alert_evidence import AlertSession
from .alerts import AlertStore, AlertStorageError

TERMINAL_CAMERA = {"stopped", "failed"}


def percentile95(values):
    ordered = sorted(values)
    return ordered[max(0, (len(ordered) * 95 + 99) // 100 - 1)] if ordered else None


def camera_worker(camera_id, source, options, stop, packets, events, *,
                  capture_factory=None, pipeline_factory=CameraPipeline, silence_native=True):
    """Spawn target. Optional factories isolate hardware/model boundaries in tests."""
    if silence_native:
        # Native FFmpeg/OpenCV errors can include URL userinfo. Silence ONLY this
        # process; emit structured error codes instead of raw exception messages.
        os.environ["OPENCV_FFMPEG_LOGLEVEL"] = "-8"
        # Some OpenCV builds (including 5.x wheels) omit this optional binding.
        set_log_level = getattr(cv2, "setLogLevel", None)
        if set_log_level is not None:
            set_log_level(0)
        with open(os.devnull, "w") as sink:
            os.dup2(sink.fileno(), 2)
    capture = None

    def notify(status, error_code):
        put_latest(events, {"status": status, "error_code": error_code,
                            "connection_id": capture.connection_id if capture else 0,
                            "epoch": capture.epoch if capture else 0,
                            "metrics": capture.counters() if capture else {}})

    kwargs = {"factory": capture_factory} if capture_factory is not None else {}
    capture = CaptureLoop(source, options, stop, notify, **kwargs)
    reader = threading.Thread(target=capture.run, name="camera-capture", daemon=True)
    reader.start()
    pipeline = None
    evidence = None
    connection = None
    processed = inferred = dropped_stale = dropped_output = 0
    latencies = deque(maxlen=120)
    try:
        while not stop.is_set():
            try:
                frame = capture.frames.get(timeout=0.05)
            except queue.Empty:
                if not reader.is_alive():
                    notify("failed", "capture_worker_stopped")
                    break
                continue
            if (not capture.valid_connection(frame.connection_id, frame.capture_epoch)
                    or time.monotonic() - frame.captured_monotonic > options["max_frame_age_s"]):
                dropped_stale += 1
                continue
            if connection != frame.connection_id:
                if evidence is not None:
                    evidence.close("source_reconnected")
                source_id = f"{camera_id}/connection-{frame.connection_id}"
                pipeline = pipeline_factory(source_id, options)
                evidence = AlertSession.from_settings(options.get("_alerts_root"), options["settings"],
                                                       "camera", camera_id, source_id)
                connection = frame.connection_id
            metadata = pipeline.process(frame)
            inferred += 1
            if stop.is_set():
                break
            image = frame.image
            height, width = image.shape[:2]
            scale = min(1.0, options["preview_max_edge"] / max(width, height))
            if scale < 1:
                image = cv2.resize(image, (max(1, round(width * scale)), max(1, round(height * scale))))
            ok, encoded = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, options["jpeg_quality"]])
            published = time.monotonic()
            if not ok:
                raise RuntimeError("jpeg_encoding_failed")
            if (not capture.valid_connection(frame.connection_id, frame.capture_epoch)
                    or published - frame.captured_monotonic > options["max_frame_age_s"]):
                dropped_stale += 1
                continue
            processed += 1
            latency = (published - frame.captured_monotonic) * 1000
            latencies.append(latency)
            metrics = {**capture.counters(), "processed_frames": processed, "inferred_frames": inferred,
                       "dropped_stale_frames": dropped_stale, "dropped_output_frames": dropped_output,
                       "processing_fps": processed / max(published - capture.started, 1e-9),
                       "pipeline_latency_ms": latency, "pipeline_p95_ms": percentile95(latencies)}
            packet = {**metadata, "type": "frame", "camera_id": camera_id, "sequence": processed,
                      "camera_source_id": source.id,
                      "connection_id": frame.connection_id, "frame_id": frame.frame_id,
                      "timestamp_s": frame.timestamp_s, "timestamp_source": "capture_monotonic",
                      "captured_at": frame.captured_at,
                      "published_at": datetime.now(timezone.utc).isoformat(),
                      "preview_width": image.shape[1], "preview_height": image.shape[0],
                      "sensor_timestamp_available": False,
                      "latency_origin": "opencv_read_return", "metrics": metrics,
                      "_capture_monotonic": frame.captured_monotonic, "_epoch": frame.capture_epoch,
                      "_jpeg": encoded.tobytes()}
            if evidence is not None:
                packet["alert_ids"] = evidence.feed(frame.frame_id, frame.timestamp_s,
                                                     metadata.get("forecasts", []), jpeg=packet["_jpeg"],
                                                     shape=image.shape[:2],
                                                     observed_monotonic=frame.captured_monotonic)
                # Include persistence overhead; a slow store must not publish a stale live frame.
                published = time.monotonic()
                if (not capture.valid_connection(frame.connection_id, frame.capture_epoch)
                        or published - frame.captured_monotonic > options["max_frame_age_s"]):
                    dropped_stale += 1
                    continue
                latency = (published - frame.captured_monotonic) * 1000
                latencies[-1] = latency
                metrics.update(pipeline_latency_ms=latency, pipeline_p95_ms=percentile95(latencies),
                               processing_fps=processed / max(published - capture.started, 1e-9))
                packet["published_at"] = datetime.now(timezone.utc).isoformat()
            dropped_output += put_latest(packets, packet)
    except Exception as exc:
        notify("failed", "alert_storage_unavailable" if isinstance(exc, AlertStorageError)
               else ("anticipation_" + exc.code) if isinstance(exc, ArtifactError)
               else "model_or_processing_failed:" + type(exc).__name__)
    finally:
        stop.set()
        reader.join(timeout=min(options["read_timeout_s"] + 0.2, 2.0))
        if evidence is not None:
            try:
                evidence.close("camera_stopped")
            except AlertStorageError:
                notify("failed", "alert_storage_unavailable")
        # A wedged native read is confined to this process. The parent provides
        # bounded termination; no cross-thread release() races the native decoder.
        for channel in (packets, events):
            if hasattr(channel, "cancel_join_thread"):
                channel.cancel_join_thread()


class CameraSession:
    def __init__(self, source: CameraSource, request: CameraStart, *, worker_target=camera_worker,
                 context=None, stop_timeout=4.0, model_root=None, alerts_root=None, anticipation_model=None):
        self.id = uuid.uuid4().hex[:12]
        self.anticipation_model = anticipation_model
        self.source, self.request = source, request
        self.stop_timeout = stop_timeout
        self._context = context or mp.get_context("spawn")
        self._stop = self._context.Event()
        self._packets = self._context.Queue(maxsize=1)
        self._events = self._context.Queue(maxsize=16)
        worker_options = request.model_dump()
        if model_root is not None:
            worker_options["_anticipation_model_root"] = str(model_root)
        self.alerts_root = alerts_root
        if alerts_root is not None:
            worker_options["_alerts_root"] = str(alerts_root)
        self._process = self._context.Process(target=worker_target,
                                              args=(self.id, source, worker_options, self._stop,
                                                    self._packets, self._events), daemon=True)
        self._lock = threading.RLock()
        self._state, self._error = "starting", None
        self._epoch = self._connection = 0
        self._latest = None
        self._metrics = {}
        self._acks = deque(maxlen=120)
        self._ack_count = 0
        self._clients = 0
        self._stopping = self._closed = self._forced = False
        self._monitor = threading.Thread(target=self._watch, name=f"camera-{self.id}", daemon=True)

    def start(self):
        try:
            self._process.start()
            self._monitor.start()
        except Exception:
            self._state, self._error = "failed", "worker_start_failed"
            self._stop.set()
            self._close_queues()
            raise RuntimeError("Camera worker could not start") from None

    @property
    def active(self):
        with self._lock:
            return self._state not in TERMINAL_CAMERA or self._process.is_alive()

    def _event(self, event):
        with self._lock:
            if self._stopping or self._state in TERMINAL_CAMERA or event["epoch"] < self._epoch:
                return
            self._epoch = event["epoch"]
            self._connection = event["connection_id"]
            self._state, self._error = event["status"], event["error_code"]
            self._metrics.update(event.get("metrics", {}))
            if self._state != "streaming":
                self._latest = None

    def _drain_events(self):
        for _ in range(32):
            try:
                self._event(self._events.get_nowait())
            except queue.Empty:
                return

    def _watch(self):
        try:
            while True:
                self._drain_events()
                try:
                    packet = self._packets.get(timeout=0.05)
                except queue.Empty:
                    packet = None
                self._drain_events()
                if packet is not None:
                    with self._lock:
                        if (not self._stopping and self._state not in TERMINAL_CAMERA
                                and packet["_epoch"] >= self._epoch):
                            self._epoch, self._connection = packet["_epoch"], packet["connection_id"]
                            self._latest = packet
                            self._metrics.update(packet["metrics"])
                            self._state, self._error = "streaming", None
                if not self._process.is_alive():
                    self._drain_events()
                    self._interrupt_alerts()
                    with self._lock:
                        self._latest = None
                        if self._stopping:
                            self._state = "stopped"
                        elif self._state not in TERMINAL_CAMERA:
                            self._state, self._error = "failed", "worker_exited"
                    return
        except (OSError, ValueError, EOFError):
            with self._lock:
                self._latest = None
                if not self._stopping:
                    self._state, self._error = "failed", "worker_channel_closed"

    def snapshot(self) -> CameraStatus:
        with self._lock:
            age = ((time.monotonic() - self._latest["_capture_monotonic"]) * 1000
                   if self._latest is not None else None)
            fresh = self._state == "streaming" and age is not None and age <= self.request.max_frame_age_s * 1000
            metrics = {**self._metrics, "last_frame_age_ms": age, "ack_samples": self._ack_count,
                       "ack_latency_ms": self._acks[-1] if self._acks else None,
                       "ack_p95_ms": percentile95(self._acks)}
            return CameraStatus(id=self.id, source_id=self.source.id, status=self._state,
                                connection_id=self._connection, error_code=self._error,
                                stale=not fresh, has_frame=fresh, forced_stop=self._forced,
                                settings=self.request, metrics=CameraMetrics(**metrics),
                                anticipation_model=self.anticipation_model)

    def latest(self):
        with self._lock:
            packet = self._latest
            if (packet is None or self._state != "streaming"
                    or time.monotonic() - packet["_capture_monotonic"] > self.request.max_frame_age_s):
                return None
            return packet

    def to_wire(self, packet, last_sequence):
        output = {k: v for k, v in packet.items() if not k.startswith("_")}
        output["jpeg_base64"] = base64.b64encode(packet["_jpeg"]).decode("ascii")
        output["image_format"] = "jpeg"
        output["delivery_skipped"] = max(0, packet["sequence"] - last_sequence - 1) if last_sequence else 0
        output["fresh_for_ms"] = max(0.0, (self.request.max_frame_age_s -
                                            (time.monotonic() - packet["_capture_monotonic"])) * 1000)
        return output

    def acknowledge(self, packet):
        latency = max(0.0, (time.monotonic() - packet["_capture_monotonic"]) * 1000)
        with self._lock:
            self._acks.append(latency)
            self._ack_count += 1

    def add_client(self, maximum=4):
        with self._lock:
            if self._clients >= maximum:
                raise RuntimeError("Camera client limit reached")
            self._clients += 1

    def remove_client(self):
        with self._lock:
            self._clients = max(0, self._clients - 1)

    def _close_queues(self):
        if self._closed:
            return
        self._closed = True
        for channel in (self._packets, self._events):
            channel.cancel_join_thread()
            channel.close()

    def _interrupt_alerts(self):
        if self.alerts_root is not None and self.request.settings.alerts.enabled:
            try:
                AlertStore(self.alerts_root).interrupt_pending(source_kind="camera", run_id=self.id)
            except AlertStorageError:
                with self._lock:
                    self._error = "alert_storage_unavailable"

    def stop(self):
        with self._lock:
            if self._closed:
                return self.snapshot()
            self._stopping = True
            self._state = "stopping"
            self._latest = None
            self._stop.set()
        if self._process.pid is not None:
            self._process.join(timeout=self.stop_timeout)
            if self._process.is_alive():
                self._forced = True
                self._process.terminate()
                self._process.join(timeout=1)
            if self._process.is_alive():
                self._process.kill()
                self._process.join(timeout=1)
        if self._monitor.is_alive():
            self._monitor.join(timeout=1)
        self._interrupt_alerts()
        with self._lock:
            self._state, self._error = "stopped", None
            self._close_queues()
        return self.snapshot()


class CameraManager:
    def __init__(self, sources: dict[str, CameraSource], *, worker_target=camera_worker,
                 stop_timeout=4.0, max_history=16, model_root=None, alerts_root=None):
        self.sources = dict(sources)
        self.worker_target, self.stop_timeout, self.max_history = worker_target, stop_timeout, max_history
        self.model_root = model_root
        self.alerts_root = alerts_root
        self._sessions: dict[str, CameraSession] = {}
        self._lock = threading.RLock()

    def start(self, request: CameraStart):
        with self._lock:
            if request.source_id not in self.sources:
                raise KeyError(request.source_id)
            if any(s.active for s in self._sessions.values()):
                raise RuntimeError("Stop the active camera before starting another source")
            # DIP-69: resolve the active model once; the session keeps it after later activations.
            settings = resolve_settings(self.model_root, request.settings)
            request = request.model_copy(update={"settings": settings})
            manifest = preflight(self.model_root, settings.model_dump())
            while len(self._sessions) >= self.max_history:
                key = next(iter(self._sessions))
                self._sessions.pop(key).stop()
            session = CameraSession(self.sources[request.source_id], request, worker_target=self.worker_target,
                                     stop_timeout=self.stop_timeout, model_root=self.model_root,
                                     alerts_root=self.alerts_root,
                                     anticipation_model=resolved_model(settings, manifest))
            self._sessions[session.id] = session
            session.start()
            return session.snapshot()

    def get(self, camera_id):
        with self._lock:
            return self._sessions.get(camera_id)

    def list(self):
        with self._lock:
            return [s.snapshot() for s in reversed(list(self._sessions.values()))]

    def shutdown(self):
        with self._lock:
            sessions = list(self._sessions.values())
        for session in sessions:
            session.stop()
