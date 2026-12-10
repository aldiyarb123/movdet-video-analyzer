"""DIP-56: real process isolation, latest-frame flow and HTTP/WebSocket lifecycle."""
from __future__ import annotations

import base64
import json
import queue
import threading
import time

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from src.backend.app import create_app
from src.backend.camera_models import CameraSource, CameraStart, load_camera_sources
from src.backend.cameras import CameraManager, camera_worker
from src.backend.config import Settings
from src.backend.schemas import JobStatus
from src.vision.live_capture import CaptureLoop, put_latest

SECRET_URL = "rtsp://test-user:secret-password@example.invalid/private?token=secret-token"


class FakeCapture:
    counter = 0
    attempts = 0

    def __init__(self, source, options):
        self.source = source
        self.reads = 0
        self.released = False
        FakeCapture.attempts += 1
        self.attempt = FakeCapture.attempts
        if source.id == "unavailable":
            raise RuntimeError(source.url)

    def isOpened(self):
        return True

    def read(self):
        time.sleep(0.01)
        if self.source.id == "reconnect" and self.attempt == 1 and self.reads >= 6:
            return False, None
        image = np.full((48, 64, 3), FakeCapture.counter % 200, np.uint8)
        FakeCapture.counter += 1
        self.reads += 1
        return True, image

    def release(self):
        self.released = True


class FakePipeline:
    def __init__(self, source_id, options):
        self.source_id = source_id

    def process(self, frame):
        time.sleep(0.04)  # deliberately slower than capture
        return {"source_id": self.source_id, "frame_id": frame.frame_id,
                "width": frame.image.shape[1], "height": frame.image.shape[0],
                "detections": [{"track_id": 1, "class": "person", "confidence": 0.9,
                                "box_xyxy": [5, 5, 25, 40]}], "poses": [], "interactions": []}


def fake_worker(camera_id, source, options, stop, packets, events):
    camera_worker(camera_id, source, options, stop, packets, events,
                  capture_factory=FakeCapture, pipeline_factory=FakePipeline, silence_native=False)


def quiet_fake_worker(camera_id, source, options, stop, packets, events):
    if hasattr(cv2, "setLogLevel"):
        del cv2.setLogLevel  # also exercise OpenCV builds without this optional API
    camera_worker(camera_id, source, options, stop, packets, events,
                  capture_factory=FakeCapture, pipeline_factory=FakePipeline)


def stubborn_worker(camera_id, source, options, stop, packets, events):
    while True:
        time.sleep(1)  # models an uninterruptible native capture/model call


def crash_worker(camera_id, source, options, stop, packets, events):
    return  # unexpected exit without a terminal event


def eventually(check, timeout=8):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = check()
        if value:
            return value
        time.sleep(0.01)
    raise AssertionError("Camera state did not become ready")


@pytest.fixture
def manager():
    sources = {name: CameraSource(name, "rtsp", name, url=SECRET_URL)
               for name in ("fake", "reconnect", "unavailable")}
    result = CameraManager(sources, worker_target=fake_worker, stop_timeout=0.5)
    try:
        yield result
    finally:
        result.shutdown()


@pytest.fixture
def client(tmp_path, manager):
    app = create_app(Settings(data_dir=tmp_path / "api", processor="stub",
                              camera_ack_timeout_s=0.4), camera_manager=manager)
    with TestClient(app) as result:
        yield result


def request(source="fake", **kwargs):
    return CameraStart(source_id=source, reconnect_min_s=0.05, reconnect_max_s=0.1, **kwargs)


def start(client, source="fake", **kwargs):
    response = client.post("/api/cameras", json=request(source, **kwargs).model_dump())
    assert response.status_code == 201, response.text
    return response.json()["id"]


def next_frame(websocket):
    for _ in range(30):
        message = websocket.receive_json()
        if message["type"] == "frame":
            return message
        assert message["status"] != "failed", message
    raise AssertionError("No frame arrived")


def ack(websocket, frame):
    websocket.send_json({"type": "ack", "sequence": frame["sequence"],
                         "frame_id": frame["frame_id"], "connection_id": frame["connection_id"]})


def test_source_registry_public_fields_never_include_credentials(tmp_path):
    path = tmp_path / "cameras.json"
    path.write_text(json.dumps({"entrance": {"kind": "rtsp", "url": SECRET_URL, "label": "Entrance"}}))
    sources = load_camera_sources(path)
    assert "webcam-0" in sources and "entrance" in sources
    assert sources["entrance"].public() == {"id": "entrance", "kind": "rtsp", "label": "Entrance"}
    assert "secret" not in repr(sources["entrance"])


@pytest.mark.parametrize("data", [[], {"bad/id": {"kind": "webcam"}},
                                   {"camera": {"kind": "rtsp", "url": SECRET_URL, "unknown": 1}},
                                   {"camera": {"kind": "rtsp", "url": 123}},
                                   {"camera": {"kind": "rtsp", "url": "http://invalid"}}])
def test_bad_registry_errors_do_not_echo_private_input(tmp_path, data):
    path = tmp_path / "cameras.json"
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError) as error:
        load_camera_sources(path)
    assert "secret" not in str(error.value) and "rtsp://" not in str(error.value)


def test_latest_queue_discards_old_data_and_never_grows():
    q = queue.Queue(maxsize=1)
    assert put_latest(q, "first") == 0
    assert put_latest(q, "second") == 1
    assert q.qsize() == 1 and q.get_nowait() == "second"


def test_capture_loop_copies_pixels_releases_decoder_and_bounds_queue():
    stop = threading.Event()
    shared = np.zeros((48, 64, 3), np.uint8)

    class Capture:
        released = False

        def isOpened(self):
            return True

        def read(self):
            shared.fill(7)
            stop.set()
            return True, shared

        def release(self):
            self.released = True

    cap = Capture()
    capture = CaptureLoop(CameraSource("test", "webcam"), request().model_dump(), stop,
                          lambda *_: None, factory=lambda *_: cap)
    capture.run()
    frame = capture.frames.get_nowait()
    shared.fill(99)
    assert frame.image[0, 0, 0] == 7 and frame.frame_id == 0
    assert frame.timestamp_s >= 0 and frame.capture_epoch > 0
    assert cap.released and capture.frames.qsize() == 0


def test_worker_is_independent_bounded_and_keeps_current_frames(manager):
    created = manager.start(request())
    session = manager.get(created.id)
    frame = eventually(lambda: session.latest())
    assert session._process.pid is not None and session._process.is_alive()
    assert frame["camera_id"] == created.id and frame["source_id"].startswith(created.id + "/")
    assert frame["width"] == 64 and frame["height"] == 48
    eventually(lambda: session.snapshot().metrics.dropped_capture_frames > 0)
    snapshot = session.snapshot()
    assert snapshot.status == "streaming" and snapshot.metrics.capture_fps > snapshot.metrics.processing_fps
    assert snapshot.metrics.pipeline_latency_ms is not None and not snapshot.stale
    assert "secret" not in snapshot.model_dump_json()
    stopped = session.stop()
    assert stopped.status == "stopped" and not stopped.has_frame and not session._process.is_alive()


def test_production_worker_logging_guard_supports_opencv_without_set_log_level():
    manager = CameraManager({"fake": CameraSource("fake", "webcam")}, worker_target=quiet_fake_worker)
    try:
        created = manager.start(request())
        assert eventually(lambda: manager.get(created.id).latest())
    finally:
        manager.shutdown()


def test_one_active_source_stop_is_idempotent_and_restart_has_new_session(manager):
    first = manager.start(request())
    with pytest.raises(RuntimeError, match="active"):
        manager.start(request())
    manager.get(first.id).stop()
    assert manager.get(first.id).stop().status == "stopped"
    second = manager.start(request())
    assert second.id != first.id
    assert manager.get(first.id).latest() is None


def test_reconnect_clears_old_frame_and_resets_processing_source(manager):
    created = manager.start(request("reconnect"))
    session = manager.get(created.id)
    packet = eventually(lambda: (p if (p := session.latest()) and p["connection_id"] >= 2 else None))
    assert packet["source_id"].endswith("connection-2")
    assert packet["frame_id"] >= 6 and packet["timestamp_s"] > 0
    assert session.snapshot().metrics.reconnects >= 1


def test_source_failure_is_reconnecting_and_never_exposes_credentials(manager):
    created = manager.start(request("unavailable"))
    session = manager.get(created.id)
    eventually(lambda: session.snapshot().metrics.read_failures > 0)
    status = session.snapshot()
    assert status.status == "reconnecting" and status.stale and not status.has_frame
    assert status.error_code == "source_unavailable"
    assert "secret" not in status.model_dump_json()


def test_stopping_a_native_call_that_ignores_cancellation_is_bounded():
    manager = CameraManager({"fake": CameraSource("fake", "webcam")},
                            worker_target=stubborn_worker, stop_timeout=0.15)
    try:
        created = manager.start(request())
        session = manager.get(created.id)
        started = time.monotonic()
        stopped = session.stop()
        assert time.monotonic() - started < 3
        assert stopped.status == "stopped" and stopped.forced_stop
        assert not session._process.is_alive()
    finally:
        manager.shutdown()


def test_unexpected_worker_exit_becomes_failure():
    manager = CameraManager({"fake": CameraSource("fake", "webcam")}, worker_target=crash_worker)
    try:
        created = manager.start(request())
        session = manager.get(created.id)
        eventually(lambda: session.snapshot().status == "failed")
        assert session.snapshot().error_code == "worker_exited" and session.latest() is None
    finally:
        manager.shutdown()


def test_history_is_bounded_after_repeated_sessions():
    manager = CameraManager({"fake": CameraSource("fake", "webcam")}, worker_target=stubborn_worker,
                            stop_timeout=0.05, max_history=2)
    try:
        first = manager.start(request())
        manager.get(first.id).stop()
        for _ in range(2):
            job = manager.start(request())
            manager.get(job.id).stop()
        assert len(manager.list()) == 2 and manager.get(first.id) is None
    finally:
        manager.shutdown()


def test_camera_http_lifecycle_and_unknown_sources(client):
    sources = client.get("/api/cameras/sources")
    assert sources.status_code == 200 and "secret" not in sources.text
    assert client.post("/api/cameras", json={"source_id": "unknown"}).status_code == 404
    assert client.get("/api/cameras/missing").status_code == 404
    camera_id = start(client)
    assert client.post("/api/cameras", json={"source_id": "fake"}).status_code == 409
    assert client.get("/api/cameras").json()["cameras"][0]["id"] == camera_id
    response = client.post(f"/api/cameras/{camera_id}/stop")
    assert response.status_code == 200 and response.json()["status"] == "stopped"


@pytest.mark.parametrize("options", [{"source_id": "rtsp://user:secret@host"},
                                      {"source_id": "fake", "max_frame_age_s": -1},
                                      {"source_id": "fake", "settings": {"backend": "mog2"}},
                                      {"source_id": "fake", "reconnect_min_s": 2, "reconnect_max_s": 1}])
def test_invalid_camera_requests_do_not_start_workers(client, options):
    assert client.post("/api/cameras", json=options).status_code == 422
    assert client.get("/api/cameras").json()["cameras"] == []


def test_finite_video_jobs_finish_while_camera_is_running(client, manager, tmp_path):
    camera_id = start(client)
    path = tmp_path / "video.avi"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 10, (64, 48))
    for _ in range(10):
        writer.write(np.full((48, 64, 3), 80, np.uint8))
    writer.release()
    response = client.post("/api/jobs", files={"video": ("video.avi", path.read_bytes(), "video/x-msvideo")})
    assert response.status_code == 201
    job = client.app.state.manager.wait(response.json()["id"])
    assert job.status == JobStatus.done
    assert manager.get(camera_id)._process.is_alive()
    assert client.get(f"/api/cameras/{camera_id}").json()["status"] not in ("stopped", "failed")


def test_websocket_atomically_matches_pixels_metadata_and_ack_latency(client, manager):
    camera_id = start(client)
    with client.websocket_connect(f"/api/cameras/{camera_id}/stream") as ws:
        frame = next_frame(ws)
        image = cv2.imdecode(np.frombuffer(base64.b64decode(frame["jpeg_base64"]), np.uint8), 1)
        assert image.shape[:2] == (frame["preview_height"], frame["preview_width"])
        assert abs(float(image.mean()) - frame["frame_id"] % 200) < 2
        assert frame["detections"][0]["box_xyxy"] == [5, 5, 25, 40]
        assert frame["source_id"].endswith("connection-" + str(frame["connection_id"]))
        assert frame["latency_origin"] == "opencv_read_return" and not frame["sensor_timestamp_available"]
        assert "secret" not in json.dumps(frame)
        ack(ws, frame)
        second = next_frame(ws)
        assert second["frame_id"] > frame["frame_id"] and second["sequence"] > frame["sequence"]
        ack(ws, second)
    eventually(lambda: manager.get(camera_id).snapshot().metrics.ack_samples > 0)
    assert manager.get(camera_id).snapshot().metrics.ack_p95_ms is not None


def test_slow_viewer_gets_latest_frame_after_ack_instead_of_a_backlog(client):
    camera_id = start(client)
    with client.websocket_connect(f"/api/cameras/{camera_id}/stream") as ws:
        first = next_frame(ws)
        time.sleep(0.2)
        ack(ws, first)
        second = next_frame(ws)
        assert second["sequence"] > first["sequence"] + 1
        assert second["delivery_skipped"] >= 1
        ack(ws, second)


def test_missing_ack_disconnects_without_stopping_capture(client, manager):
    camera_id = start(client)
    with client.websocket_connect(f"/api/cameras/{camera_id}/stream") as ws:
        next_frame(ws)
        with pytest.raises(WebSocketDisconnect) as error:
            for _ in range(10):
                ws.receive_json()
        assert error.value.code == 1008
    assert manager.get(camera_id)._process.is_alive()


@pytest.mark.parametrize("bad", ["not-json", {"type": "ack", "sequence": 99999},
                                  {"type": "command", "stop": True}])
def test_bad_websocket_messages_close_cleanly(client, bad):
    camera_id = start(client)
    with client.websocket_connect(f"/api/cameras/{camera_id}/stream") as ws:
        next_frame(ws)
        ws.send_text(bad) if isinstance(bad, str) else ws.send_json(bad)
        with pytest.raises(WebSocketDisconnect) as error:
            for _ in range(10):
                ws.receive_json()
        assert error.value.code == 1008


def test_untrusted_browser_origin_and_unknown_session_are_rejected(client):
    camera_id = start(client)
    with pytest.raises(WebSocketDisconnect) as error:
        with client.websocket_connect(f"/api/cameras/{camera_id}/stream", headers={"origin": "https://untrusted.invalid"}):
            pass
    assert error.value.code == 1008
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/api/cameras/missing/stream"):
            pass


def test_websocket_subscription_does_not_create_another_capture(client, manager):
    camera_id = start(client)
    session = manager.get(camera_id)
    pid = session._process.pid
    for _ in range(2):
        with client.websocket_connect(f"/api/cameras/{camera_id}/stream") as ws:
            frame = next_frame(ws)
            ack(ws, frame)
    assert len(manager.list()) == 1 and session._process.pid == pid


def test_application_shutdown_stops_camera_children(tmp_path):
    manager = CameraManager({"fake": CameraSource("fake", "webcam")}, worker_target=stubborn_worker,
                            stop_timeout=0.1)
    app = create_app(Settings(data_dir=tmp_path), camera_manager=manager)
    with TestClient(app) as client:
        camera_id = start(client)
        session = manager.get(camera_id)
    assert session.snapshot().status == "stopped" and not session._process.is_alive()
