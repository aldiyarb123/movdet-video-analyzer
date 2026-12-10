"""Camera lifecycle and an ACK-paced, atomic frame/overlay WebSocket (DIP-56)."""
from __future__ import annotations

import asyncio
import time

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect

from .camera_models import CameraList, CameraSources, CameraStart, CameraStatus
from .cameras import TERMINAL_CAMERA
from src.vision.anticipation_artifact import ArtifactError


def camera_router(manager, settings):
    router = APIRouter(prefix="/api/cameras", tags=["cameras"])

    def session(camera_id):
        found = manager.get(camera_id)
        if found is None:
            raise HTTPException(404, "Camera session not found.")
        return found

    @router.get("/sources", response_model=CameraSources)
    def sources():
        """Public source IDs/labels only; URLs and credentials remain server-side."""
        return {"sources": [s.public() for s in manager.sources.values()]}

    @router.post("", response_model=CameraStatus, status_code=201,
                 responses={404: {"description": "Unknown configured source"},
                            503: {"description": "GRU artifact or selected inference device unavailable"},
                            409: {"description": "A camera is already active"}})
    def start(request: CameraStart):
        try:
            return manager.start(request)
        except KeyError:
            raise HTTPException(404, "Camera source is not configured.") from None
        except ArtifactError as exc:
            raise HTTPException(503, {"code": exc.code, "message": str(exc)}) from None
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from None

    @router.get("", response_model=CameraList)
    def history():
        return {"cameras": manager.list()}

    @router.get("/{camera_id}", response_model=CameraStatus)
    def status(camera_id: str):
        return session(camera_id).snapshot()

    @router.post("/{camera_id}/stop", response_model=CameraStatus)
    def stop(camera_id: str):
        return session(camera_id).stop()

    @router.websocket("/{camera_id}/stream")
    async def stream(websocket: WebSocket, camera_id: str):
        origin = websocket.headers.get("origin")
        if origin is not None and origin not in settings.camera_allowed_origins:
            await websocket.close(code=1008, reason="Camera origin is not allowed")
            return
        camera = manager.get(camera_id)
        if camera is None:
            await websocket.close(code=1008, reason="Camera session not found")
            return
        try:
            camera.add_client()
        except RuntimeError:
            await websocket.close(code=1008, reason="Camera client limit reached")
            return
        receive_task = None
        try:
            await websocket.accept()
            receive_task = asyncio.create_task(websocket.receive_json())
            pending = None
            last_sequence = 0
            last_status = None
            last_connection = 0
            status_sent = 0.0
            pending_since = 0.0

            async def send(payload):
                await asyncio.wait_for(websocket.send_json(payload), timeout=settings.camera_send_timeout_s)

            while True:
                now = time.monotonic()
                if receive_task.done():
                    try:
                        message = receive_task.result()
                    except (ValueError, TypeError, KeyError):
                        await websocket.close(code=1008, reason="Invalid acknowledgement JSON")
                        return
                    if not isinstance(message, dict) or message.get("type") != "ack":
                        await websocket.close(code=1008, reason="Expected a frame acknowledgement")
                        return
                    sequence = message.get("sequence")
                    if isinstance(sequence, bool) or not isinstance(sequence, int) or not 1 <= sequence <= last_sequence:
                        await websocket.close(code=1008, reason="Invalid acknowledgement sequence")
                        return
                    if pending is not None and sequence == pending["sequence"]:
                        ids_are_ints = all(isinstance(message.get(k), int) and not isinstance(message[k], bool)
                                           for k in ("frame_id", "connection_id"))
                        if (not ids_are_ints or message.get("frame_id") != pending["frame_id"]
                                or message.get("connection_id") != pending["connection_id"]):
                            await websocket.close(code=1008, reason="Acknowledgement frame does not match")
                            return
                        camera.acknowledge(pending)
                        pending = None
                    # Duplicate/retired ACKs have no effect on a newer frame.
                    receive_task = asyncio.create_task(websocket.receive_json())
                snapshot = camera.snapshot()
                status_key = (snapshot.status, snapshot.connection_id, snapshot.stale, snapshot.error_code)
                if snapshot.status != "streaming" or snapshot.connection_id != last_connection:
                    pending = None
                if status_key != last_status or now - status_sent >= 0.5:
                    await send({"type": "status", **snapshot.model_dump(mode="json")})
                    last_status, status_sent = status_key, now
                last_connection = snapshot.connection_id
                if snapshot.status in TERMINAL_CAMERA:
                    await websocket.close(code=1000)
                    return
                if pending is not None and now - pending_since > settings.camera_ack_timeout_s:
                    await websocket.close(code=1008, reason="Frame acknowledgement timed out")
                    return
                packet = camera.latest()
                if packet is not None and pending is None and packet["sequence"] > last_sequence:
                    await send(camera.to_wire(packet, last_sequence))
                    pending, pending_since = packet, time.monotonic()
                    last_sequence = packet["sequence"]
                await asyncio.sleep(0.02)
        except WebSocketDisconnect:
            pass
        except (TimeoutError, RuntimeError):
            try:
                await websocket.close(code=1001)
            except RuntimeError:
                pass
        finally:
            if receive_task is not None:
                receive_task.cancel()
                await asyncio.gather(receive_task, return_exceptions=True)
            camera.remove_client()

    return router
