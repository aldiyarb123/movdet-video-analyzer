"""Exercise the real camera HTTP/WS contract without recording images (DIP-56).

Run against a local API: python -m src.backend.camera_probe --source-id webcam-0
Only aggregate measurements are written. ACK is sent after JPEG decode/validation;
it measures read-return -> decode -> ACK, not sensor exposure or screen scanout.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import platform
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen

import cv2
import numpy as np
from websockets.asyncio.client import connect

from .cameras import percentile95


def api_json(base, path, data=None):
    payload = json.dumps(data).encode() if data is not None else None
    request = Request(base.rstrip("/") + path, data=payload,
                      headers={"Content-Type": "application/json"})
    with urlopen(request, timeout=15) as response:
        return json.load(response)


async def measure(base, camera, duration, startup_timeout, slow_client_s=0.0):
    started_at = datetime.now(timezone.utc).isoformat()
    path = f"/api/cameras/{camera['id']}"
    ws_url = ("wss://" + base[8:] if base.startswith("https://") else "ws://" + base[7:])
    started = time.monotonic()
    first = last = None
    first_sequence = first_frame_id = last_sequence = last_frame_id = None
    last_timestamp = -1.0
    connection = None
    connections, states, sizes = set(), set(), set()
    decodes, pipeline = [], []
    frames = skipped = detections = poses = feature_frames = ready_candidates = 0
    async with connect(ws_url.rstrip("/") + path + "/stream", max_size=32 * 1024 * 1024,
                       max_queue=1, close_timeout=1) as ws:
        while True:
            now = time.monotonic()
            if first is None and now - started > startup_timeout:
                raise TimeoutError("No live frame before startup timeout")
            if first is not None and now - first >= duration:
                break
            raw = await asyncio.wait_for(ws.recv(), timeout=3)
            message = json.loads(raw)
            if message["type"] == "status":
                states.add(message["status"])
                if message["status"] in ("failed", "stopped"):
                    raise RuntimeError("Camera ended: " + str(message.get("error_code")))
                continue
            if message["type"] != "frame":
                raise ValueError("Unexpected camera message")
            begin = time.monotonic()
            jpeg = base64.b64decode(message["jpeg_base64"], validate=True)
            image = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
            if image is None or image.shape[:2] != (message["preview_height"], message["preview_width"]):
                raise ValueError("Frame JPEG dimensions do not match metadata")
            if message["source_id"] != f"{camera['id']}/connection-{message['connection_id']}":
                raise ValueError("Observation belongs to a different connection")
            sequence, frame_id = message["sequence"], message["frame_id"]
            if last_sequence is not None and (sequence <= last_sequence or frame_id <= last_frame_id):
                raise ValueError("Frame IDs must increase, including after reconnect")
            if message["timestamp_s"] < last_timestamp:
                raise ValueError("Capture time went backwards")
            if connection is not None and message["connection_id"] < connection:
                raise ValueError("Old connection frame delivered after a newer connection")
            for detection in message["detections"]:
                x1, y1, x2, y2 = detection["box_xyxy"]
                if not (0 <= x1 <= x2 <= message["width"] and 0 <= y1 <= y2 <= message["height"]):
                    raise ValueError("Detection is outside this frame")
            decodes.append((time.monotonic() - begin) * 1000)
            pipeline.append(message["metrics"]["pipeline_latency_ms"])
            frames += 1
            detections += len(message["detections"])
            poses += len(message["poses"])
            feature_frames += int(message["feature_sampled"])
            ready_candidates += sum(c["ready"] for c in message["interactions"])
            skipped += message["delivery_skipped"]
            connections.add(message["connection_id"])
            sizes.add((message["width"], message["height"], message["preview_width"], message["preview_height"]))
            if first is None:
                first = time.monotonic()
                first_sequence, first_frame_id = sequence, frame_id
            last = time.monotonic()
            last_sequence, last_frame_id = sequence, frame_id
            last_timestamp, connection = message["timestamp_s"], message["connection_id"]
            if slow_client_s:
                await asyncio.sleep(slow_client_s)
            await ws.send(json.dumps({"type": "ack", "sequence": sequence, "frame_id": frame_id,
                                      "connection_id": connection}))
        # Let the final ACK reach the server before collecting its metrics.
        await asyncio.sleep(0.05)
    snapshot = await asyncio.to_thread(api_json, base, path)
    elapsed = max((last or started) - (first or started), 1e-9)
    return {"started_at": started_at, "completed_at": datetime.now(timezone.utc).isoformat(),
            "source_id": camera["source_id"], "request": camera["settings"],
            "client_platform": platform.platform(), "python": platform.python_version(),
            "opencv": cv2.__version__, "frames_received": frames,
            "measured_stream_s": round(elapsed, 3),
            "delivered_fps": round(max(0, frames - 1) / elapsed, 3),
            "startup_s": round((first or started) - started, 3),
            "sequence_span": [first_sequence, last_sequence], "frame_id_span": [first_frame_id, last_frame_id],
            "connections": sorted(connections), "states_seen": sorted(states),
            "sizes_original_then_preview": sorted(sizes), "delivery_skipped": skipped,
            "detections_received": detections, "poses_received": poses,
            "feature_frames_received": feature_frames, "ready_candidate_rows": ready_candidates,
            "decode_p95_ms": percentile95(decodes), "received_pipeline_p95_ms": percentile95(pipeline),
            "slow_client_s": slow_client_s, "server": snapshot,
            "latency_definition": "OpenCV read-return to client JPEG decode and ACK arrival at server; "
                                  "excludes camera sensor/driver/decoder buffering and display scanout",
            "images_saved": False}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument("--source-id", default="webcam-0")
    parser.add_argument("--device", choices=("cpu", "mps", "cuda:0"), default="cpu")
    parser.add_argument("--features", action="store_true")
    parser.add_argument("--duration", type=float, default=15)
    parser.add_argument("--startup-timeout", type=float, default=60)
    parser.add_argument("--slow-client-s", type=float, default=0)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    if not args.api.startswith(("http://", "https://")):
        parser.error("--api must be an HTTP(S) base URL")
    if args.duration <= 0 or args.startup_timeout <= 0 or not 0 <= args.slow_client_s < 4:
        parser.error("Durations must be positive and slow client delay must be below four seconds")
    camera = api_json(args.api, "/api/cameras", {"source_id": args.source_id, "device": args.device,
        "settings": {"classes": ["person", "backpack", "laptop", "suitcase"],
                     "features": {"enabled": args.features}}})
    try:
        report = asyncio.run(measure(args.api, camera, args.duration, args.startup_timeout, args.slow_client_s))
    finally:
        stopped = api_json(args.api, f"/api/cameras/{camera['id']}/stop", {})
    report["stop_status"], report["forced_stop"] = stopped["status"], stopped["forced_stop"]
    output = json.dumps(report, indent=2) + "\n"
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(output)
    print(output)


if __name__ == "__main__":
    main()
