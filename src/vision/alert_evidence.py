"""Bounded, opt-in pre/post-roll from already observed frames (DIP-60).

Recording is a downstream consumer. Neither buffered nor future clip frames are
ever fed back to the detector, feature extractor, GRU or forecast timestamps.
"""
from __future__ import annotations

import math
import subprocess
import threading
import time
import uuid
from collections import deque
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np

from src.backend.alert_models import AlertSettings
from src.backend.alerts import AlertStore
from src.backend.telegram import notifier_for

FPS = 10.0
MAX_FRAMES = 310
MAX_BYTES = 8 * 1024 * 1024
MAX_PENDING = 4
MAX_ENCODINGS = 4  # one running, three queued; covers a simultaneous MAX_PENDING flush


def encode_clip(path, frames):
    """Encode finite source-time samples to browser-playable H.264, with bounded I/O."""
    import imageio_ffmpeg

    path.parent.mkdir(parents=True, exist_ok=True)
    token = uuid.uuid4().hex
    avi, mp4 = path.parent / f"{token}.tmp.avi", path.parent / f"{token}.tmp.mp4"
    writer = None
    try:
        first = cv2.imdecode(np.frombuffer(frames[0][2], np.uint8), cv2.IMREAD_COLOR)
        if first is None:
            raise ValueError("invalid_evidence_jpeg")
        h, w = first.shape[:2]
        w, h = max(2, w - w % 2), max(2, h - h % 2)
        writer = cv2.VideoWriter(str(avi), cv2.VideoWriter_fourcc(*"MJPG"), FPS, (w, h))
        if not writer.isOpened():
            raise RuntimeError("evidence_writer_unavailable")
        start, end = frames[0][0], frames[-1][0]
        count = max(1, int(round((end - start) * FPS)) + 1)
        index, decoded_index, decoded = 0, -1, None
        for step in range(count):
            timestamp = start + step / FPS
            while index + 1 < len(frames) and frames[index + 1][0] <= timestamp + 1e-9:
                index += 1
            if index != decoded_index:
                decoded = cv2.imdecode(np.frombuffer(frames[index][2], np.uint8), cv2.IMREAD_COLOR)
                if decoded is None:
                    raise ValueError("invalid_evidence_jpeg")
                decoded = cv2.resize(decoded, (w, h))
                decoded_index = index
            writer.write(decoded)
        writer.release()
        writer = None
        subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-n",
                        "-i", str(avi), "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        "-preset", "fast", "-crf", "23", "-movflags", "+faststart", str(mp4)],
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=30, check=True)
        if not mp4.is_file() or mp4.stat().st_size == 0:
            raise RuntimeError("empty_evidence_clip")
        mp4.replace(path)
        times = [r[0] for r in frames]
        return {"start_s": start, "end_s": end, "fps": FPS, "frames": count, "width": w, "height": h,
                "sample_timestamps_s": times, "gaps_s": [[a, b] for a, b in zip(times, times[1:]) if b - a > 0.5],
                "codec": "h264"}
    finally:
        if writer is not None:
            writer.release()
        avi.unlink(missing_ok=True)
        mp4.unlink(missing_ok=True)


class AlertSession:
    def __init__(self, store, policy, source_kind, run_id, source_id, *,
                 encoder=encode_clip, notifier=None, on_ingest=None, _allow_test_fixture=False):
        self.store = store
        self.notifier = notifier  # DIP-73: optional Telegram delivery for NEW alerts
        self.on_ingest = on_ingest  # DIP-79: called right after AlertStore.ingest (timing only)
        self.policy = policy if isinstance(policy, AlertSettings) else AlertSettings.model_validate(policy)
        self.source_kind, self.run_id, self.source_id = source_kind, run_id, source_id
        self.encoder, self._allow_test_fixture = encoder, _allow_test_fixture
        self.ring, self.pending = deque(), {}
        self.ring_bytes = 0
        self._last_time = self._last_frame = None
        self._last_sample = -math.inf
        self._shape = None
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="alert-clip")
        self._slots = threading.BoundedSemaphore(MAX_ENCODINGS)
        self._futures = []
        self._closed = False

    @classmethod
    def from_settings(cls, root, settings, source_kind, run_id, source_id):
        policy = AlertSettings.model_validate(settings.get("alerts", {}))
        if not policy.enabled:
            return None
        if root is None or not settings.get("anticipation", {}).get("enabled"):
            raise ValueError("Persistent alerts require a configured store and anticipation")
        return cls(AlertStore(root), policy, source_kind, run_id, source_id, notifier=notifier_for(root))

    def _drain(self):
        remaining = []
        for future in self._futures:
            if future.done():
                future.result()  # A persistence error must not silently lose evidence status.
            else:
                remaining.append(future)
        self._futures = remaining

    def _fail(self, alert_id, code):
        self.store.update_clip(alert_id, state="failed", error_code=code, url=None)

    def _finish(self, alert_id, reason=None):
        pending = self.pending.pop(alert_id)
        frames = pending["frames"]
        if not frames:
            self._fail(alert_id, "no_evidence_frames")
            return
        if not self._slots.acquire(blocking=False):
            self._fail(alert_id, "clip_encoder_capacity")
            return
        try:
            self.store.update_clip(alert_id, state="encoding")
        except Exception:
            self._slots.release()
            raise
        def work():
            try:
                try:
                    info = self.encoder(self.store.clip_path(alert_id), frames)
                except (ImportError, OSError, ValueError, RuntimeError, cv2.error, subprocess.SubprocessError):
                    self._fail(alert_id, "clip_encoding_failed")
                    return
                pre = frames[0][0] <= pending["start"] + 1 / FPS + 1e-9
                post = reason is None and frames[-1][0] >= pending["end"] - 1 / FPS - 1e-9
                self.store.update_clip(alert_id, **info, state="ready" if pre and post else "partial",
                                       url=f"/api/alerts/{alert_id}/clip", pre_roll_complete=pre,
                                       post_roll_complete=post, error_code=reason or (None if pre and post else "roll_truncated"))
            finally:
                self._slots.release()
        self._futures.append(self._pool.submit(work))

    def feed(self, frame_id, timestamp_s, forecasts, *, image=None, jpeg=None, shape=None,
             observed_monotonic=None):
        if self._closed:
            raise RuntimeError("Alert session is closed")
        self._drain()
        if (not math.isfinite(timestamp_s) or timestamp_s < 0
                or self._last_time is not None and (timestamp_s <= self._last_time or frame_id <= self._last_frame)):
            raise ValueError("Evidence frames must be an increasing source prefix")
        self._last_time, self._last_frame = timestamp_s, frame_id
        changes = []
        for record in forecasts:
            if (record["source_id"] != self.source_id or record["frame_id"] != frame_id
                    or abs(record["observation_time_s"] - timestamp_s) > 1e-6):
                raise ValueError("Forecast/evidence frame identity mismatch")
            if observed_monotonic is not None and time.monotonic() - observed_monotonic >= record["horizon_s"]:
                continue
            result = self.store.ingest(record, self.policy, self.source_kind, self.run_id,
                                       _allow_test_fixture=self._allow_test_fixture)
            if result is not None:
                changes.append(result)
                if self.on_ingest is not None:
                    self.on_ingest(record, result)
        ids = [r["alert"]["id"] for r in changes]
        if self.notifier is not None:
            self._notify([r["alert"] for r in changes if r["created"]], image, jpeg)
        if not self.policy.save_clips:
            return ids
        if timestamp_s - self._last_sample < 1 / FPS - 1e-9 and not changes:
            for alert_id, pending in list(self.pending.items()):
                if timestamp_s >= pending["end"] - 1e-9:
                    self._finish(alert_id)
            return ids
        if jpeg is None:
            if not isinstance(image, np.ndarray) or image.dtype != np.uint8 or image.ndim != 3 or image.shape[2] != 3:
                raise ValueError("Evidence requires the current BGR image or JPEG")
            h, w = image.shape[:2]
            scale = min(1.0, 960 / max(h, w))
            preview = cv2.resize(image, (max(2, round(w * scale)), max(2, round(h * scale)))) if scale < 1 else image
            ok, encoded = cv2.imencode(".jpg", preview, [cv2.IMWRITE_JPEG_QUALITY, 70])
            if not ok:
                raise ValueError("Evidence JPEG encoding failed")
            jpeg, shape = encoded.tobytes(), preview.shape[:2]
        if self._shape is not None and shape != self._shape:
            for alert_id in list(self.pending):
                self._finish(alert_id, "resolution_changed")
            self.ring.clear()
            self.ring_bytes = 0
        self._shape = shape
        self._last_sample = timestamp_s
        sample = (timestamp_s, frame_id, jpeg)
        self.ring.append(sample)
        self.ring_bytes += len(jpeg)
        while self.ring and (timestamp_s - self.ring[0][0] > self.policy.pre_roll_s + 1e-9
                             or len(self.ring) > MAX_FRAMES or self.ring_bytes > MAX_BYTES):
            self.ring_bytes -= len(self.ring.popleft()[2])
        for result in changes:
            alert = result["alert"]
            alert_id = alert["id"]
            if result["created"]:
                if len(self.pending) >= MAX_PENDING:
                    self._fail(alert_id, "clip_candidate_capacity")
                else:
                    self.pending[alert_id] = {"frames": list(self.ring), "bytes": self.ring_bytes,
                                              "start": alert["clip"]["requested_start_s"],
                                              "end": alert["clip"]["requested_end_s"]}
            elif alert_id in self.pending:
                self.pending[alert_id]["end"] = alert["clip"]["requested_end_s"]
        for alert_id, pending in list(self.pending.items()):
            if (not pending["frames"] or pending["frames"][-1][0] < timestamp_s) and timestamp_s <= pending["end"] + 1e-9:
                pending["frames"].append(sample)
                pending["bytes"] += len(jpeg)
            if pending["bytes"] > MAX_BYTES or len(pending["frames"]) > MAX_FRAMES:
                self.pending.pop(alert_id)
                self._fail(alert_id, "clip_buffer_capacity")
            elif timestamp_s >= pending["end"] - 1e-9:
                self._finish(alert_id)
        return ids

    def _notify(self, created, image, jpeg):
        """Queue one delivery per new alert; merged forecasts never notify again."""
        if not created:
            return
        frame = jpeg if jpeg is not None else (image.copy() if isinstance(image, np.ndarray) else None)
        for alert in created:
            try:
                self.notifier.submit(alert, frame)
            except Exception:
                pass  # notification must never break alert creation or video processing

    def close(self, reason="source_ended"):
        if self._closed:
            return
        self._closed = True
        try:
            for alert_id in list(self.pending):
                covered = self._last_time is not None and self._last_time >= self.pending[alert_id]["end"] - 1e-9
                self._finish(alert_id, None if covered else reason)
        finally:
            self._pool.shutdown(wait=True)
        self._drain()
        self.ring.clear()
        self.ring_bytes = 0

    def __enter__(self):
        return self

    def __exit__(self, exc_type, *_):
        self.close("processing_interrupted" if exc_type else "source_ended")
