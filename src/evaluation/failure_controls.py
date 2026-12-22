"""DIP-80: fault-injection controls for capture, decoding and queue failures.

Runs the REAL backend components (FastAPI app, JobManager, video decoding,
CameraManager with spawned workers, CaptureLoop, camera_worker, the DIP-52
feature extractor and ForecastSession) against controllable fake sources.
Only two boundaries are replaced: the camera device (scripted captures) and
the YOLO detector (returns no detections). No trained model is used: the
low-FPS control loads an explicitly untrained test-fixture GRU artifact.

    python -m src.evaluation.failure_controls --out out/controls

Writes out/controls/<run_id>/{results.json,report.md} and, unless
--no-evidence, docs/evidence/dip-63-controls.json (read by aa_final) and
docs/evidence/dip-80-failure-recovery.md. Every `passed` is computed from the
checks of the run; manual items keep `passed: null`.
"""
from __future__ import annotations

import argparse
import json
import queue
import subprocess
import sys
import tempfile
import threading
import time
import tracemalloc
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np

from src.backend.camera_models import CameraSource, CameraStart
from src.backend.cameras import CameraManager, camera_worker
from src.backend.schemas import DEFAULT_CLASSES

ROOT = Path(__file__).resolve().parents[2]
TEST_FILE = "tests/test_failure_recovery.py"
COMMAND = "python -m src.evaluation.failure_controls --out out/controls"
SECRET_URL = "rtsp://controls-user:controls-secret@example.invalid/stream"
FAST_SHAPE = (480, 640, 3)  # 0.92 MB per frame: an unbounded backlog would be visible immediately


# --------------------------------------------------------------------------- fakes
class ScriptedCapture:
    """A cv2.VideoCapture stand-in whose behaviour is scripted by source id.

    disconnect: 8 frames, then read() fails (unplug); the next 2 opens fail (device
                absent); later opens stream normally.
    flapping:   every connection delivers 5 frames, then read() fails.
    lowfps:     one frame every 0.5 s (2 FPS).
    fast:       640x480 frames as fast as possible (~2 ms per read).
    """
    attempts: dict[str, int] = {}

    def __init__(self, source, options):
        self.source, self.reads = source, 0
        self.attempt = ScriptedCapture.attempts[source.id] = ScriptedCapture.attempts.get(source.id, 0) + 1
        if source.id == "disconnect" and self.attempt in (2, 3):
            raise RuntimeError(source.url)  # the worker must never expose this text

    def isOpened(self):
        return True

    def read(self):
        sid = self.source.id
        time.sleep({"lowfps": 0.5, "fast": 0.002}.get(sid, 0.01))
        if (sid == "disconnect" and self.attempt == 1 and self.reads >= 8) or (sid == "flapping" and self.reads >= 5):
            return False, None
        self.reads += 1
        shape = FAST_SHAPE if sid == "fast" else (48, 64, 3)
        return True, np.full(shape, self.reads % 200, np.uint8)

    def release(self):
        pass


class ScriptedPipeline:
    """Stands in for CameraPipeline (detector + features); takes a fixed time per frame."""
    delay_s = 0.02

    def __init__(self, source_id, options):
        self.source_id = source_id

    def process(self, frame):
        time.sleep(self.delay_s)
        return {"source_id": self.source_id, "frame_id": frame.frame_id, "width": frame.image.shape[1],
                "height": frame.image.shape[0], "detections": [], "poses": [], "interactions": []}


class SlowPipeline(ScriptedPipeline):
    delay_s = 0.1  # 10 FPS processing against a ~500 FPS source


def controls_worker(camera_id, source, options, stop, packets, events):
    """Spawn target: the real camera_worker with the scripted device and pipeline."""
    camera_worker(camera_id, source, options, stop, packets, events, capture_factory=ScriptedCapture,
                  pipeline_factory=ScriptedPipeline, silence_native=False)


@contextmanager
def fake_detector(delay_s: float = 0.0):
    """Replace the Ultralytics YOLO boundary with a detector that finds nothing (delay_s per frame)."""
    class Boxes:
        id = None
        xyxy = np.zeros((0, 4))
        cls = conf = np.zeros(0)

        def __len__(self):
            return 0

    class YOLO:
        names = dict(enumerate(DEFAULT_CLASSES))  # the classes a default job asks for

        def __init__(self, *_, **__):
            pass

        def track(self, *, source, **_):
            time.sleep(delay_s)
            return [SimpleNamespace(boxes=Boxes(), names=self.names)]

    missing = object()
    saved = sys.modules.get("ultralytics", missing)
    sys.modules["ultralytics"] = SimpleNamespace(YOLO=YOLO)
    try:
        yield
    finally:
        if saved is missing:
            sys.modules.pop("ultralytics", None)
        else:
            sys.modules["ultralytics"] = saved


def write_video(path: Path, frames: int, fourcc="MJPG", size=(128, 96), fps=10) -> Path:
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*fourcc), fps, size)
    if not writer.isOpened():
        raise RuntimeError(f"OpenCV cannot write {fourcc} test videos")
    for i in range(frames):
        writer.write(np.full((size[1], size[0], 3), 20 + i % 200, np.uint8))
    writer.release()
    return path


def truncate(path: Path, keep: float = 0.5) -> bytes:
    data = path.read_bytes()
    return data[:int(len(data) * keep)]


# --------------------------------------------------------------------------- records
def check(name: str, expected: str, observed, ok: bool) -> dict:
    return {"check": name, "expected": expected, "observed": observed, "passed": bool(ok)}


def record(scenario, fault, expected, checks, measurements, recovery, test, evidence) -> dict:
    """`passed` is ALWAYS derived from the checks; an empty check list is a failure."""
    return {"scenario": scenario, "kind": "automated", "injected_fault": fault, "expected": expected,
            "observed": "; ".join(f"{k}={_fmt(v)}" for k, v in measurements.items()),
            "measurements": measurements, "checks": checks, "recovery": recovery,
            "passed": bool(checks) and all(c["passed"] for c in checks),
            "evidence": {**evidence, "test": f"{TEST_FILE}::{test}"}}


def _fmt(value):
    return f"{value:.3f}" if isinstance(value, float) else value


def eventually(condition, timeout, interval=0.005):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = condition()
        if value:
            return value
        time.sleep(interval)
    return None


def camera_request(source_id, **kwargs):
    return CameraStart(source_id=source_id, reconnect_min_s=0.05, reconnect_max_s=0.1, **kwargs)


# --------------------------------------------------------------------------- scenarios
def camera_disconnect(evidence, *, worker_target=controls_worker, source_id="disconnect", min_open_failures=2):
    """Unplug during streaming: read() fails, then the device is absent for two opens."""
    sources = {source_id: CameraSource(source_id, "rtsp", source_id, url=SECRET_URL)}
    manager = CameraManager(sources, worker_target=worker_target, stop_timeout=0.5)
    statuses, fault_at, recovered_at, old_after, recovered = [], None, None, 0, None
    try:
        session = manager.get(manager.start(camera_request(source_id)).id)
        first = eventually(session.latest, 10)
        end = time.monotonic() + 8
        while time.monotonic() < end:
            snap = session.snapshot()
            if not statuses or statuses[-1] != (snap.status, snap.error_code):
                statuses.append((snap.status, snap.error_code))
            if snap.status == "reconnecting" and fault_at is None:
                fault_at = time.monotonic()
            packet = session.latest()
            if fault_at is not None and packet:
                if packet["connection_id"] >= 2 and recovered is None:
                    recovered, recovered_at = packet, time.monotonic()
                elif packet["connection_id"] < 2 and recovered is not None:
                    old_after += 1
            if recovered is not None and time.monotonic() - recovered_at > 0.3:
                break
            time.sleep(0.005)
        final = session.snapshot()
        stopped = session.stop()
    finally:
        manager.shutdown()
    m = final.metrics
    recovery_s = (recovered_at - fault_at) if recovered_at and fault_at else None
    measurements = {"status_sequence": " > ".join(s if not e else f"{s}({e})" for s, e in statuses),
                    "read_failures": m.read_failures, "reconnects": m.reconnects,
                    "recovered_connection_id": recovered["connection_id"] if recovered else None,
                    "recovery_s": recovery_s, "old_connection_frames_after_recovery": old_after,
                    "final_status": final.status, "stop_status": stopped.status}
    checks = [
        check("streams_before_fault", "a frame before the fault", bool(first), bool(first)),
        check("reports_reconnecting", "status reconnecting with error_code source_unavailable",
              measurements["status_sequence"], ("reconnecting", "source_unavailable") in statuses),
        check("counts_failures", f"read_failures >= {1 + min_open_failures}, reconnects >= {1 + min_open_failures}",
              f"{m.read_failures}/{m.reconnects}",
              m.read_failures >= 1 + min_open_failures and m.reconnects >= 1 + min_open_failures),
        check("recovers_new_connection", "frames from connection >= 2 with a new processing source id",
              recovered and recovered["source_id"],
              bool(recovered) and recovered["source_id"].endswith(f"connection-{recovered['connection_id']}")),
        check("recovery_time_bounded", "recovery_s <= 3.0 (backoff 0.05 s doubling to 0.1 s)", recovery_s,
              recovery_s is not None and recovery_s <= 3.0),
        check("no_old_frames_after_recovery", "0 frames of the old connection after recovery", old_after,
              old_after == 0),
        check("streaming_after_recovery", "final status streaming", final.status, final.status == "streaming"),
        check("credentials_not_exposed", "source URL secrets absent from status", "checked",
              "controls-secret" not in final.model_dump_json() and "secret" not in str(statuses)),
        check("stops_cleanly", "status stopped after stop", stopped.status, stopped.status == "stopped"),
    ]
    return record("camera disconnect during live processing",
                  "scripted capture: read() fails after 8 frames, the next 2 opens raise (device absent)",
                  "status reconnecting/source_unavailable, bounded backoff, new connection resumes, "
                  "no stale frames, API never exposes credentials",
                  checks, measurements,
                  "CaptureLoop reconnects with backoff 0.05 s -> 0.1 s (defaults 0.25 s -> 5 s); the "
                  "worker builds a new pipeline for the new connection_id and drops frames of the old one",
                  "test_camera_disconnect_recovers", evidence)


def _upload(client, name, data, content_type="video/x-msvideo"):
    return client.post("/api/jobs", files={"video": (name, data, content_type)})


def _wait(client, job_id, timeout=20):
    return eventually(lambda: (j if (j := client.get(f"/api/jobs/{job_id}").json())["status"]
                               in ("done", "failed", "cancelled") else None), timeout, 0.02)


def corrupt_input(evidence, workdir: Path):
    from fastapi.testclient import TestClient

    from src.backend.app import create_app
    from src.backend.config import Settings

    good_avi = write_video(workdir / "intact.avi", 30)
    cut_avi = truncate(write_video(workdir / "cut-source.avi", 50))
    cut_mp4 = truncate(write_video(workdir / "cut-source.mp4", 30, "mp4v"))
    rejected, health, m = {}, [], {}
    with fake_detector(), TestClient(create_app(Settings(data_dir=workdir / "api", processor="pipeline"))) as c:
        for name, data, ctype in (("zero_length.mp4", b"", "video/mp4"),
                                  ("random_bytes.mp4", np.random.default_rng(80).bytes(65536), "video/mp4"),
                                  ("truncated.mp4", cut_mp4, "video/mp4")):
            response = _upload(c, name, data, ctype)
            rejected[name] = (response.status_code, response.json().get("detail"))
            health.append(c.get("/api/health").status_code)
        response = _upload(c, "truncated.avi", cut_avi)
        truncated = _wait(c, response.json()["id"]) if response.status_code == 201 else {}
        health.append(c.get("/api/health").status_code)
        response = _upload(c, "intact.avi", good_avi.read_bytes())
        intact = _wait(c, response.json()["id"]) if response.status_code == 201 else {}
        health.append(c.get("/api/health").status_code)
    for name, (code, detail) in rejected.items():
        m[f"{name}_http"] = code
        m[f"{name}_detail"] = detail
    m.update({"truncated.avi_job": truncated.get("status"), "truncated.avi_error": truncated.get("error"),
              "truncated.avi_frames_decoded": truncated.get("frames_decoded"),
              "truncated.avi_frames_declared": truncated.get("frames_declared"),
              "intact.avi_job": intact.get("status"), "intact.avi_frames_decoded": intact.get("frames_decoded"),
              "intact.avi_frames_declared": intact.get("frames_declared"), "health_codes": health})
    reason = (truncated.get("error") or "")
    checks = [
        check("zero_length_rejected", "HTTP 400", rejected["zero_length.mp4"][0], rejected["zero_length.mp4"][0] == 400),
        check("random_bytes_rejected", "HTTP 422 'The file is not a readable video.'", rejected["random_bytes.mp4"],
              rejected["random_bytes.mp4"] == (422, "The file is not a readable video.")),
        check("truncated_mp4_rejected", "HTTP 422 (index/moov atom missing)", rejected["truncated.mp4"][0],
              rejected["truncated.mp4"][0] == 422),
        check("truncated_avi_fails_with_reason",
              "job failed: 'Input video is truncated or corrupt: decoded N of 50 frames'", reason,
              truncated.get("status") == "failed"
              and "Input video is truncated or corrupt: decoded" in reason and reason.endswith("of 50 frames")),
        check("truncated_avi_counts_recorded", "frames_declared 50, frames_decoded < 45",
              f"{truncated.get('frames_decoded')}/{truncated.get('frames_declared')}",
              truncated.get("frames_declared") == 50 and (truncated.get("frames_decoded") or 99) < 45),
        check("intact_video_after_faults_done", "next intact upload done, 30 of 30 frames",
              f"{intact.get('status')} {intact.get('frames_decoded')}/{intact.get('frames_declared')}",
              intact.get("status") == "done" and intact.get("frames_decoded") == intact.get("frames_declared") == 30),
        check("service_healthy", "/api/health 200 after every fault", health, all(h == 200 for h in health)),
    ]
    return record("corrupt or unsupported video",
                  "uploads: zero-length file, 64 KiB random bytes named .mp4, MP4 cut at 50 %, MJPG AVI cut at 50 %",
                  "unreadable files rejected at upload (400/422); a decodable but truncated file fails its job "
                  "with an explicit reason; the service keeps serving and the next intact file succeeds",
                  checks, m,
                  "nothing to recover per file: the job fails fast, its error is stored, the worker thread "
                  "takes the next job", "test_corrupt_input_is_rejected_or_failed_with_reason", evidence)


def _drain(channel, into):
    while True:
        try:
            into.append(channel.get_nowait())
        except queue.Empty:
            return


def run_worker(source_id, pipeline, duration_s, *, consume_every_s=0.0, trace=False):
    """The real camera_worker in a thread with plain queues of the production sizes."""
    stop, packets, events = threading.Event(), queue.Queue(maxsize=1), queue.Queue(maxsize=16)
    options = CameraStart(source_id=source_id).model_dump()
    source = CameraSource(source_id, "rtsp", source_id, url=SECRET_URL)
    if trace:
        tracemalloc.start()
        tracemalloc.reset_peak()
    thread = threading.Thread(target=camera_worker, daemon=True, args=("ctl", source, options, stop, packets, events),
                              kwargs={"capture_factory": ScriptedCapture, "pipeline_factory": pipeline,
                                      "silence_native": False})
    got, seen_events, max_packets = [], [], 0
    thread.start()
    end = time.monotonic() + duration_s
    while time.monotonic() < end:
        max_packets = max(max_packets, packets.qsize())
        if consume_every_s:
            time.sleep(consume_every_s)
        _drain(packets, got)
        _drain(events, seen_events)
        time.sleep(0.005)
    stop_started = time.monotonic()
    stop.set()
    thread.join(timeout=5)
    stop_s = time.monotonic() - stop_started
    peak = tracemalloc.get_traced_memory()[1] if trace else None
    if trace:
        tracemalloc.stop()
    _drain(packets, got)
    _drain(events, seen_events)
    return {"packets": got, "events": seen_events, "max_packets": max_packets, "stop_s": stop_s,
            "alive": thread.is_alive(), "peak_bytes": peak}


def _fixture_forecaster(workdir: Path):
    """An UNTRAINED test-fixture GRU (zero weights). Used only to show which inputs are refused."""
    import torch

    from src.vision.anticipation import ForecastSession, load_gru
    from src.vision.export_gru import export_artifact
    from src.vision.gru_model import ActionGRU
    from src.vision.interaction_features import FEATURE_NAMES, SCHEMA_VERSION, FeatureConfig

    config = FeatureConfig()
    meta = {"format_version": "motionscope-gru-v1", "purpose": "test_fixture",
            "model_version": "dip80-untrained-fixture", "schema_version": SCHEMA_VERSION,
            "feature_names": list(FEATURE_NAMES), "feature_config": config.to_dict(),
            "pose_model": "yolo11n-pose.pt", "pose_confidence": 0.25, "detector_model": "yolo11n.pt",
            "tracker": "bytetrack", "detection_confidence": 0.35, "labels": ["none", "pickup", "handover"],
            "horizons_s": [1.0], "architecture": {"hidden_size": 8, "num_layers": 1},
            "normalization": {"fit_split": "train", "mean": [0.0] * len(FEATURE_NAMES),
                              "std": [1.0] * len(FEATURE_NAMES)},
            "temperature": [1.0], "thresholds": {"pickup": [0.6], "handover": [0.6]},
            "training": {"data_version": "none", "split_version": "none", "run_id": "dip80-not-trained"},
            "handover_target": "receiver_first_contact_during_confirmed_transfer"}
    model = ActionGRU(hidden_size=8, num_layers=1)
    with torch.no_grad():
        for parameter in model.parameters():
            parameter.zero_()
    export_artifact(model.state_dict(), meta, workdir / "models" / "fixture")
    settings = {"features": {**config.to_dict(), "enabled": True}, "anticipation": {"enabled": True}}
    loaded = load_gru(workdir / "models", "fixture", settings, [1.0], allow_test_fixture=True)
    return lambda: ForecastSession(loaded, [1.0])


def _feed(fps: float, duration_s: float, new_session):
    """Synthetic scene on a fake clock (provided timestamps): two people and a backpack."""
    from src.vision.frame_processing import FrameObservation, ObjectObservation
    from src.vision.interaction_features import InteractionFeatureExtractor, Keypoint, PoseDetection

    def pose(box, wrist_x):
        points = [Keypoint((box[0] + box[2]) / 2, 50.0, 0.9)] * 17
        points[9], points[10] = Keypoint(wrist_x, 50.0, 0.9), Keypoint(wrist_x + 2, 50.0, 0.9)
        return PoseDetection(tuple(box), tuple(points))

    a, b, bag = (0.0, 0.0, 80.0, 100.0), (120.0, 0.0, 200.0, 100.0), (90.0, 40.0, 110.0, 60.0)
    poses = (pose(a, 80.0), pose(b, 120.0))
    extractor, session = InteractionFeatureExtractor(), new_session()
    states, flags, ready = {}, set(), 0
    for i in range(int(duration_s * fps)):
        t = round(i / fps, 6)
        observation = FrameObservation("controls", i, t, "provided", 200, 100, (
            ObjectObservation(1, "person", 0.9, a), ObjectObservation(2, "person", 0.9, b),
            ObjectObservation(10, "backpack", 0.9, bag)))
        frame = extractor.update(observation, poses)
        if frame is None:
            continue
        ready += sum(c.ready for c in frame.candidates)
        for c in frame.candidates:
            flags.update(c.data_quality)
        for f in session.process(frame, extractor)["forecasts"]:
            states[f["state"]] = states.get(f["state"], 0) + 1
    return {"ready_candidates": ready, "states": states, "flags": sorted(flags)}


def low_fps(evidence, workdir: Path):
    new_session = _fixture_forecaster(workdir)
    two, ten, one = _feed(2, 8, new_session), _feed(10, 4, new_session), _feed(1, 8, new_session)
    live = run_worker("lowfps", ScriptedPipeline, 2.6)
    metrics = live["packets"][-1]["metrics"] if live["packets"] else {}
    statuses = [e["status"] for e in live["events"]]
    m = {"2fps_ready_candidates": two["ready_candidates"], "2fps_forecast_states": two["states"],
         "2fps_quality_flags": two["flags"], "10fps_ready_candidates": ten["ready_candidates"],
         "1fps_quality_flags": one["flags"], "live_capture_fps": metrics.get("capture_fps"),
         "live_processed_frames": metrics.get("processed_frames"),
         "live_dropped_stale_frames": metrics.get("dropped_stale_frames"),
         "live_read_failures": metrics.get("read_failures"), "live_statuses": statuses}
    insufficient_only = bool(two["states"]) and set(two["states"]) == {"insufficient_data"}
    checks = [
        check("2fps_never_ready", "0 ready candidates at 2 FPS (sample_hz 10, history 3 s)", two["ready_candidates"],
              two["ready_candidates"] == 0),
        check("2fps_reports_insufficient_data", "every forecast record is insufficient_data", two["states"],
              insufficient_only),
        check("2fps_flagged_sparse_not_warmup", "sparse_history flag after history_s; not a perpetual warmup",
              two["flags"], "sparse_history" in two["flags"]),
        check("2fps_gap_within_limit", "no time_gap at 2 FPS (0.5 s gap is not > max_gap_s 0.5)", two["flags"],
              "time_gap" not in two["flags"]),
        check("1fps_time_gap", "time_gap flag at 1 FPS (1 s > max_gap_s 0.5)", one["flags"], "time_gap" in one["flags"]),
        check("10fps_control_ready", "the same scene at 10 FPS produces ready candidates", ten["ready_candidates"],
              ten["ready_candidates"] > 0),
        check("live_2fps_streams", "capture_fps 1.5-2.5, >= 4 frames processed, 0 read failures",
              f"{_fmt(metrics.get('capture_fps'))} fps, {metrics.get('processed_frames')} frames",
              1.5 <= (metrics.get("capture_fps") or 0) <= 2.5 and (metrics.get("processed_frames") or 0) >= 4
              and metrics.get("read_failures") == 0),
        check("live_2fps_not_stale", "0 stale drops (frame age < max_frame_age_s 0.75)",
              metrics.get("dropped_stale_frames"), metrics.get("dropped_stale_frames") == 0),
        check("live_2fps_no_reconnect", "no reconnecting/failed status", statuses,
              not {"reconnecting", "failed"} & set(statuses)),
    ]
    return record("low FPS input",
                  "synthetic scene at 2 FPS (and 1 FPS) on a fake clock into the extractor and an untrained "
                  "test-fixture GRU; a scripted camera delivering 2 FPS into the real camera_worker",
                  "no forecast is issued from too few samples (insufficient_data + sparse_history); a slow "
                  "but healthy camera stays streaming",
                  checks, m,
                  "automatic: when the input rate rises, windows fill and candidates become ready; gaps "
                  "> 0.5 s reset the history (time_gap)", "test_low_fps_reports_insufficient_data", evidence)


def queue_overflow(evidence):
    run = run_worker("fast", SlowPipeline, 2.0, consume_every_s=0.25, trace=True)
    packets = run["packets"]
    metrics = packets[-1]["metrics"] if packets else {}
    latencies = [p["metrics"]["pipeline_latency_ms"] for p in packets]
    ids = [p["frame_id"] for p in packets]
    gaps = [b - a for a, b in zip(ids, ids[1:])]
    frame_mb = np.prod(FAST_SHAPE) / 2 ** 20
    captured = metrics.get("captured_frames", 0)
    m = {"captured_frames": captured, "processed_frames": metrics.get("processed_frames"),
         "dropped_capture_frames": metrics.get("dropped_capture_frames"),
         "dropped_output_frames": metrics.get("dropped_output_frames"),
         "dropped_stale_frames": metrics.get("dropped_stale_frames"),
         "capture_fps": metrics.get("capture_fps"), "processing_fps": metrics.get("processing_fps"),
         "max_latency_ms": max(latencies) if latencies else None,
         "median_frame_id_gap": float(np.median(gaps)) if gaps else None,
         "max_output_queue_items": run["max_packets"],
         "peak_traced_mb": run["peak_bytes"] / 2 ** 20, "unbounded_backlog_mb": captured * frame_mb,
         "stop_s": run["stop_s"]}
    checks = [
        check("source_faster_than_processor", "capture_fps > 5 x processing_fps",
              f"{_fmt(m['capture_fps'])} vs {_fmt(m['processing_fps'])}",
              (m["capture_fps"] or 0) > 5 * (m["processing_fps"] or 1e9)),
        check("old_frames_dropped", "dropped_capture_frames > 0", m["dropped_capture_frames"],
              (m["dropped_capture_frames"] or 0) > 0),
        check("latest_frame_policy", "delivered frame ids skip (median gap > 1)", m["median_frame_id_gap"],
              (m["median_frame_id_gap"] or 0) > 1),
        check("latency_bounded", "every delivered frame younger than max_frame_age_s (750 ms)", m["max_latency_ms"],
              bool(latencies) and max(latencies) <= 750),
        check("output_queue_bounded", "output queue never above 1 item", m["max_output_queue_items"],
              m["max_output_queue_items"] <= 1),
        check("memory_bounded", "peak traced memory < 64 MB and < 10 % of an unbounded backlog",
              f"{m['peak_traced_mb']:.1f} MB vs {m['unbounded_backlog_mb']:.0f} MB",
              m["peak_traced_mb"] < 64 and m["peak_traced_mb"] < 0.1 * m["unbounded_backlog_mb"]),
        check("stops_bounded", "worker thread stops within 2.5 s", m["stop_s"],
              m["stop_s"] <= 2.5 and not run["alive"]),
    ]
    return record("queue overflow (fast source, slow processor)",
                  "scripted 640x480 source at ~2 ms/frame, processor 100 ms/frame, consumer reads every 0.25 s",
                  "bounded memory and latency: old frames are replaced, never queued",
                  checks, m,
                  "no backlog to recover from: capture queue maxsize 1 (put_latest), output queue maxsize 1, "
                  "frames older than max_frame_age_s are dropped", "test_queue_overflow_is_bounded", evidence)


def unaffected_service(evidence, workdir: Path):
    from fastapi.testclient import TestClient

    from src.backend.app import create_app
    from src.backend.config import Settings

    cut_avi = truncate(write_video(workdir / "svc-cut.avi", 50))
    good = write_video(workdir / "svc-good.avi", 150).read_bytes()
    manager = CameraManager({"flapping": CameraSource("flapping", "rtsp", "flapping", url=SECRET_URL)},
                            worker_target=controls_worker, stop_timeout=0.5)
    health, listing, latencies, during = [], [], [], 0
    try:
        app = create_app(Settings(data_dir=workdir / "svc", processor="pipeline"), camera_manager=manager)
        with fake_detector(delay_s=0.01), TestClient(app) as c:
            created = c.post("/api/cameras", json=camera_request("flapping").model_dump())
            camera_id = created.json().get("id")
            eventually(lambda: manager.get(camera_id).snapshot().metrics.reconnects >= 1, 8)
            failing = _upload(c, "svc-cut.avi", cut_avi).json()["id"]
            second = _upload(c, "svc-good.avi", good).json()["id"]
            end = time.monotonic() + 20
            while time.monotonic() < end:
                started = time.monotonic()
                h = c.get("/api/health")
                latencies.append(time.monotonic() - started)
                health.append(h.status_code)
                jobs = c.get("/api/jobs")
                listing.append(jobs.status_code)
                states = {j["id"]: j["status"] for j in jobs.json().get("jobs", [])} if jobs.status_code == 200 else {}
                during += states.get(second) == "running" and h.status_code == 200
                if states.get(failing) in ("done", "failed") and states.get(second) in ("done", "failed"):
                    break
                time.sleep(0.02)
            jobs = {j["id"]: j for j in c.get("/api/jobs").json()["jobs"]}
            camera = c.get(f"/api/cameras/{camera_id}").json()
            stopped = c.post(f"/api/cameras/{camera_id}/stop")
    finally:
        manager.shutdown()
    f, s = jobs.get(failing, {}), jobs.get(second, {})
    m = {"camera_status_during_jobs": camera.get("status"), "camera_reconnects": camera["metrics"]["reconnects"],
         "camera_read_failures": camera["metrics"]["read_failures"], "failing_job": f.get("status"),
         "failing_job_error": f.get("error"), "second_job": s.get("status"),
         "health_requests": len(health), "health_ok_while_second_job_running": during, "health_non_200": sum(code != 200 for code in health),
         "job_list_requests": len(listing), "job_list_non_200": sum(code != 200 for code in listing),
         "max_health_latency_s": max(latencies) if latencies else None,
         "camera_stop_http": stopped.status_code}
    checks = [
        check("camera_keeps_failing", "camera reconnects >= 3 during the jobs and is not failed",
              f"{camera.get('status')}, {m['camera_reconnects']} reconnects",
              m["camera_reconnects"] >= 3 and camera.get("status") in ("connecting", "streaming", "reconnecting")),
        check("failing_job_isolated", "truncated job failed with reason", f.get("error"),
              f.get("status") == "failed" and "truncated or corrupt" in (f.get("error") or "")),
        check("second_job_completes", "the next job done", s.get("status"), s.get("status") == "done"),
        check("health_answers", "every /api/health 200, >= 5 of them while the second job runs",
              f"{m['health_requests']} requests, {during} during the second job",
              during >= 5 and m["health_non_200"] == 0),
        check("job_list_answers", "every /api/jobs 200", f"{m['job_list_requests']} requests",
              m["job_list_requests"] > 0 and m["job_list_non_200"] == 0),
        check("health_latency_bounded", "max /api/health latency < 1 s", m["max_health_latency_s"],
              m["max_health_latency_s"] is not None and m["max_health_latency_s"] < 1.0),
        check("camera_stops", "camera stop answers 200", m["camera_stop_http"], m["camera_stop_http"] == 200),
    ]
    return record("unaffected service during failures",
                  "a flapping camera (5 frames per connection) and a truncated upload, then a second job "
                  "(150 frames, detector 10 ms/frame)",
                  "the second job finishes; /api/health and /api/jobs keep answering",
                  checks, m,
                  "faults stay inside their camera process or job; the API process is not involved",
                  "test_service_is_unaffected_by_failures", evidence)


def feature_cache(evidence, *, run_tests=True):
    """Carried over from the DIP-63 placeholders: covered by an existing test file."""
    target = "tests/test_aa_labels_features.py"
    base = {"scenario": "partial or incompatible feature cache", "kind": "carried_over_existing_test",
            "injected_fault": "feature caches that are partial (no completion record), have another "
                              "schema_version or feature order, or belong to another recording",
            "expected": "read_feature_cache raises FeatureCacheError naming the problem; a complete cache is accepted",
            "recovery": "the cache is refused, never silently used (existing DIP-63 behaviour)",
            "evidence": {**evidence, "test": f"{target} -k cache",
                         "command": f"python -m pytest -q {target} -k cache"}}
    if not run_tests:
        return {**base, "observed": "not run in this invocation", "measurements": {}, "checks": [], "passed": None}
    done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", target, "-k", "cache"],
                          cwd=ROOT,
                          capture_output=True, text=True, timeout=300)
    summary = (done.stdout.strip().splitlines() or [""])[-1]
    checks = [check("existing_tests_pass", "pytest exit code 0", done.returncode, done.returncode == 0)]
    return {**base, "observed": f"pytest: {summary}", "measurements": {"pytest_summary": summary},
            "checks": checks, "passed": all(c["passed"] for c in checks)}


MANUAL = [
    {"scenario": "person crossing / ID switch", "kind": "manual",
     "injected_fault": "two people cross in front of the camera so their tracks swap or are re-assigned",
     "expected": "rows around the crossing carry possible_id_switch / identity_history and are not ready",
     "instructions": "Record a short clip of two people crossing near a backpack (own recording, not "
                     "committed). Run `python -m src.vision.detector_tracker <clip> --classes person backpack "
                     "--out out/idswitch/tracks.json --features-out out/idswitch/features.jsonl`, then check the "
                     "rows at the crossing for `possible_id_switch` or `identity_history` with `ready: false`. "
                     "Record the observed flags here."},
    {"scenario": "physical webcam unplug (manual)", "kind": "manual",
     "injected_fault": "unplug a USB webcam while it is streaming",
     "expected": "status reconnecting (source_unavailable) while unplugged, streaming on a new connection "
                 "after re-plugging, the API keeps answering",
     "instructions": "Start the backend and frontend, start a USB webcam source and open its Live Camera view, unplug the camera for ~5 s, "
                     "plug it back. Note the statuses shown by GET /api/cameras/{id} and whether frames resume. "
                     "macOS may renumber or deny the device after re-plugging; record what happens."},
    {"scenario": "network RTSP outage (manual)", "kind": "manual",
     "injected_fault": "stop an RTSP server or cut the network for 10 s during streaming",
     "expected": "read/open timeouts (read_timeout_s 1.5, open_timeout_s 3) lead to reconnecting, then streaming",
     "instructions": "Add an RTSP source to config/cameras.local.json (see config/cameras.example.json), start it, stop the RTSP server (or "
                     "disable Wi-Fi) for 10 s, restore it. Record the status sequence, reconnects and the time "
                     "until frames resume from GET /api/cameras/{id}."},
]


NOT_RUN = "not run (manual)"
EMPTY_OBSERVED = {"", NOT_RUN, "NOT RUN YET"}  # NOT RUN YET: the pre-DIP-80 placeholders


# --------------------------------------------------------------------------- run + report
def git_state():
    def git(*args):
        try:
            return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, timeout=10).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return ""
    dirty = [line for line in git("status", "--porcelain").splitlines() if "docs/evidence/" not in line]
    return git("rev-parse", "--short", "HEAD") or "unknown", bool(dirty)


def run_all(*, run_existing_tests=True, command=COMMAND) -> dict:
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:6]
    commit, dirty = git_state()
    evidence = {"command": command, "run_id": run_id, "timestamp": datetime.now(timezone.utc).isoformat(),
                "git_commit": commit, "git_dirty": dirty}
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="dip80-") as tmp:
        work = Path(tmp)
        records = [camera_disconnect(evidence), corrupt_input(evidence, work), low_fps(evidence, work),
                   queue_overflow(evidence), unaffected_service(evidence, work),
                   feature_cache(evidence, run_tests=run_existing_tests)]
    records += [{**item, "observed": NOT_RUN, "passed": None,
                 "evidence": {**evidence, "test": "manual", "command": "manual, see instructions"}}
                for item in MANUAL]
    return {"run_id": run_id, "git_commit": commit, "git_dirty": dirty, "command": command,
            "duration_s": round(time.monotonic() - started, 2), "records": records}


def _status(passed):
    return {True: "PASS", False: "FAIL"}.get(passed, "NOT RUN")


def _cell(text) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


KEY_MEASUREMENTS = {
    "camera disconnect during live processing": ["read_failures", "reconnects", "recovery_s", "final_status"],
    "corrupt or unsupported video": ["zero_length.mp4_http", "random_bytes.mp4_http", "truncated.mp4_http",
                                     "truncated.avi_job", "intact.avi_job"],
    "low FPS input": ["2fps_ready_candidates", "2fps_forecast_states", "live_capture_fps", "live_dropped_stale_frames"],
    "queue overflow (fast source, slow processor)": ["capture_fps", "processing_fps", "dropped_capture_frames",
                                                     "max_latency_ms", "peak_traced_mb"],
    "unaffected service during failures": ["second_job", "health_ok_while_second_job_running", "health_non_200",
                                           "max_health_latency_s", "camera_reconnects"],
}


def report_md(run: dict) -> str:
    records = run["records"]
    lines = ["# DIP-80: failure recovery controls", "",
             f"Generated by `{run['command']}` - run `{run['run_id']}`, commit `{run['git_commit']}`"
             f"{' (uncommitted changes)' if run['git_dirty'] else ''}, {run['duration_s']} s.", "",
             "Real backend components with scripted camera sources and a detector that returns no detections. "
             "No trained model and no real video were used; the low-FPS control uses an untrained "
             "test-fixture GRU only to show that too-sparse input is refused.", "",
             "## Summary", "", "| Scenario | Injected fault | Result | Key measurements | Recovery |",
             "|---|---|---|---|---|"]
    for r in records:
        keys = KEY_MEASUREMENTS.get(r["scenario"])
        measured = ("; ".join(f"{k}={_fmt(r['measurements'].get(k))}" for k in keys) if keys
                    else r.get("observed", ""))
        lines.append(f"| {_cell(r['scenario'])} | {_cell(r.get('injected_fault', ''))} | {_status(r.get('passed'))} | "
                     f"{_cell(measured)} | {_cell(r.get('recovery', r.get('instructions', '')))} |")
    lines += ["", "`passed` is computed from the checks below; NOT RUN marks manual items (`passed: null`).", ""]
    for r in records:
        evidence = r.get("evidence")
        lines += [f"## {r['scenario']}", "", f"- Kind: {r.get('kind', 'manual')}",
                  f"- Injected fault: {r.get('injected_fault', '')}",
                  f"- Expected: {r.get('expected', '')}", f"- Result: **{_status(r.get('passed'))}**"]
        if not r.get("checks"):
            lines += [f"- Observed: {r.get('observed', '')}"]
        if r.get("instructions"):
            lines += [f"- Instructions: {r['instructions']}"]
        lines += [f"- Evidence: `{evidence.get('test', '') if isinstance(evidence, dict) else evidence}`", ""]
        if r.get("checks"):
            lines += ["| Check | Expected | Observed | Result |", "|---|---|---|---|"]
            lines += [f"| {c['check']} | {_cell(c['expected'])} | {_cell(_fmt(c['observed']))} | "
                      f"{_status(c['passed'])} |" for c in r["checks"]]
            lines.append("")
    return "\n".join(lines) + "\n"


def recorded(entry: dict | None) -> bool:
    """A manual entry someone has filled in: a real verdict or a non-empty observation."""
    if not entry:
        return False
    observed = entry.get("observed")
    return entry.get("passed") is True or entry.get("passed") is False or (
        observed is not None and str(observed).strip() not in EMPTY_OBSERVED)


def merge_manual(records: list[dict], previous: list[dict]) -> list[dict]:
    """Automated entries come from this run; recorded manual entries are kept as they are."""
    manual = {item["scenario"] for item in MANUAL}
    kept = {e.get("scenario"): e for e in previous if isinstance(e, dict) and e.get("scenario") in manual}
    return [kept[r["scenario"]] if r["scenario"] in manual and recorded(kept.get(r["scenario"])) else r
            for r in records]


def write_outputs(run: dict, out_dir: Path | None, evidence_dir: Path | None) -> list[Path]:
    written = []
    if out_dir is not None:
        target = Path(out_dir) / run["run_id"]
        target.mkdir(parents=True, exist_ok=True)
        (target / "results.json").write_text(json.dumps(run, indent=2, default=str) + "\n", encoding="utf-8")
        (target / "report.md").write_text(report_md(run), encoding="utf-8")
        written += [target / "results.json", target / "report.md"]
    if evidence_dir is not None:
        evidence_dir = Path(evidence_dir)
        evidence_dir.mkdir(parents=True, exist_ok=True)
        controls = evidence_dir / "dip-63-controls.json"
        try:
            previous = json.loads(controls.read_text(encoding="utf-8")) if controls.is_file() else []
        except ValueError:
            raise SystemExit(f"{controls} is not valid JSON; fix it so recorded manual results are not lost")
        run = {**run, "records": merge_manual(run["records"], previous if isinstance(previous, list) else [])}
        controls.write_text(json.dumps(run["records"], indent=2, default=str) + "\n", encoding="utf-8")
        (evidence_dir / "dip-80-failure-recovery.md").write_text(report_md(run), encoding="utf-8")
        written += [evidence_dir / "dip-63-controls.json", evidence_dir / "dip-80-failure-recovery.md"]
    return written


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="DIP-80 fault-injection controls")
    ap.add_argument("--out", type=Path, default=Path("out/controls"))
    ap.add_argument("--evidence-dir", type=Path, default=ROOT / "docs" / "evidence")
    ap.add_argument("--no-evidence", action="store_true", help="do not rewrite docs/evidence")
    ap.add_argument("--skip-existing-tests", action="store_true",
                    help="do not run the carried-over pytest file (its record becomes NOT RUN)")
    args = ap.parse_args(argv)
    run = run_all(run_existing_tests=not args.skip_existing_tests)
    for path in write_outputs(run, args.out, None if args.no_evidence else args.evidence_dir):
        print(path)
    for r in run["records"]:
        print(f"{_status(r['passed']):8} {r['scenario']}")
    return 1 if any(r["passed"] is False for r in run["records"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
