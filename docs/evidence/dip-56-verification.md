# DIP-56 verification

Date: 10 December 2026 (Asia/Almaty). Branch: `DIP-56-camera-rtsp-worker`.
Base: `eb2f5eb` from DIP-52 / PR #23, which builds on DIP-49 / PR #22.

## Automated checks

`python -m pytest -q`: **172 passed**, 16.43 s (final run), with the existing
Starlette/httpx deprecation warning. This environment includes ML dependencies and
local weights, so the existing optional real-detector test also runs. CI installs
the base dependencies and can skip that optional test.

The 31 new cases cover configured/public source separation and invalid private
configuration; bounded latest-frame replacement; copied capture pixels and decoder
release; actual spawned-process isolation; independent finite upload jobs; repeated
start/stop and bounded history; reconnect with new tracker namespace; unavailable
sources; bounded forced termination of a deliberately unresponsive worker; worker
exit and app shutdown; HTTP validation; atomic JPEG/observation delivery; exact
ACKs and measured latency; slow and non-acknowledging viewers; malformed messages,
unknown sessions, browser Origin rejection and re-subscription without another
capture. The production stderr/logging path is tested with the optional OpenCV
`setLogLevel` binding absent, as in the installed 5.x wheel.

OpenAPI: regenerated with `python -m src.backend.export_openapi docs/api/openapi.json`
(16 HTTP paths). The WS contract is documented separately because OpenAPI omits it.

## Real RTSP, detector, pose and WebSocket

Hardware: **Apple M1 Pro, 16 GiB RAM, macOS 26.2 arm64**. API and decode/ACK client
run on the same machine over loopback. Input is the public 640×480, 12 FPS
`bus-pan.mp4` fixture repeated over **RTSP/TCP**, published by FFmpeg 9.0 to a
standalone **MediaMTX 1.22.1** server bound to `127.0.0.1:8554`. This exercises the
actual RTSP decoder and process/WS boundaries; it is not a mocked camera.

The fixture is a synthetic pan of Ultralytics' public `bus.jpg`. It contains people
but no selected laptop/backpack/suitcase interaction, so zero ready candidates is
expected. It is not a handover/pickup accuracy evaluation. Models: YOLO11n +
ByteTrack + YOLO11n-pose; pose/features enabled, default classes and 0.75 s maximum
application frame age. Original/JPEG dimensions remained 640×480 in every run.

The probe decodes JPEGs and validates dimensions, in-frame boxes, monotonic IDs/time
and the observation namespace before ACK. No decoded frames or webcam images are
saved. Aggregate reports: [dip-56-metrics.json](dip-56-metrics.json).

| Run | Frames received | Delivered FPS | Pipeline p95 (ms) | ACK p95 (ms) | Startup (s) |
|---|---:|---:|---:|---:|---:|
| CPU, pose/features, 15 s requested | 107 | 7.47 | 140.81 | 179.72 | 5.18 |
| MPS, pose/features, 20 s | 149 | 7.38 | 47.15 | 84.10 | 15.37 |
| MPS, publisher interruption/restart, 25 s | 148 | 6.09 | 46.31 | 84.07 | 5.55 |
| MPS, slow client waits 350 ms before ACK, 15 s | 32 | 2.09 | 53.11 | 489.96 | 5.46 |

Pipeline p95 in this table uses all received frames. Server ACK p95 uses the last
at most 120 ACKs. Delivered FPS is the inter-frame rate between first and last
decoded frames; startup is separate. Server cumulative FPS includes startup and
outages, so it is intentionally different. The first MPS run overlapped automated
tests during startup/early delivery; use the subsequent CPU run for the cleaner
uninterrupted reference. These short runs are measurements, not throughput promises
or a thermal/long-duration soak test.

In the CPU run, capture reported 220 frames, publication 108, capture replacement
110 and one stale result. With the slow viewer, 85 published frames were skipped
for that client; it received recent frames after each ACK rather than draining a
replay queue. All completed runs stopped with `forced_stop=false`.

For the interrupted publisher:

- The source loss was observed as `reconnecting`, `has_frame=false` within 0.108 s
  of the publisher's graceful SIGINT. An abrupt network blackhole instead relies
  on the read timeout/staleness rule and can take longer to report disconnection.
- A restarted publisher produced a fresh processed frame after 3.872 s, including
  reconnect backoff and fresh model/tracker initialization.
- The client received connections 1 and 2 in order, with increasing capture frame
  IDs. There were three failed reads/open attempts and three retry attempts.
- Old frames were cleared during the outage. No stale connection-1 tracker state
  was carried into connection 2.

### What latency means

The measured application path starts when `OpenCV.read()` returns and ends at
worker JPEG publication or at ACK arrival after client JPEG decode. ACK includes
the return trip. This excludes sensor exposure, camera/driver/decoder buffers and
display scanout. `latency_origin=opencv_read_return` and
`sensor_timestamp_available=false` are transmitted explicitly. Sensor-to-display
latency has **not** been measured. The probe does not render a browser window.

## Physical Mac webcam

After the user granted macOS camera permission, the actual `webcam-0` device was
opened through AVFoundation on the same M1 Pro. Two runs exercised capture,
YOLO11n/ByteTrack, optional pose/features, JPEG encoding and a real decode/ACK client.
Original and preview images were 640×480. Only aggregate measurements were saved;
no webcam images, clips, keypoints or individual boxes were written to disk.

| Device | Stream interval (s) | Frames received | Delivered FPS | Pipeline p95 (ms) | ACK p95 (ms) | Startup (s) |
|---|---:|---:|---:|---:|---:|---:|
| MPS | 20.039 | 560 | 27.90 | 39.58 | 73.18 | 8.48 |
| CPU | 10.031 | 98 | 9.67 | 141.52 | 172.52 | 5.03 |

The MPS client skipped 33 published frames while continuing to receive current
images. CPU processing replaced 278 queued capture frames and discarded one stale
result while models initialized. Both sessions stopped cleanly with
`forced_stop=false`, without read failures or reconnect attempts. The initial MPS
probe spent an additional approximately 10 s closing a full WS receive buffer;
this does not enter its inter-frame FPS measurement. The probe now bounds WS close
to one second; the subsequent CPU run completed its startup and stream interval in
15.12 s. Camera/model complexity and pose sampling affect throughput; these are
short integration measurements, not action-quality or long-duration guarantees.

The earlier permission-denied attempt was resolved by the user's normal macOS
permission change. No permission database was modified by the implementation.

## Deployment limits

The deployment includes nginx WebSocket Upgrade forwarding, localhost origins for
ports 5173/8000/8080, private-registry exclusions from Docker/Git, and pose weights
in the Docker build. Docker Desktop's daemon was unavailable in this session, so
the container build and nginx runtime were not exercised. A browser live-view UI
belongs to DIP-59; its draw/ACK/scaling/expiry requirements are in
[DIP-56](../action-anticipation/dip-56.md#websocket-contract-and-handoff-to-asylkhan-dip-59).
Only one API process is supported for the current process-local camera manager.

## Reproduction

Install dependencies and run the server and probe as documented in
[DIP-56](../action-anticipation/dip-56.md). For the RTSP stand, install the official
[MediaMTX standalone binary](https://mediamtx.org/docs/kickoff/install) and
[FFmpeg publishing tools](https://mediamtx.org/docs/features/publish-and-read).
Use a MediaMTX config with RTSP bound to loopback, TCP transport, other protocols
disabled and a publisher path. Example fields follow the official
[configuration reference](https://mediamtx.org/docs/references/configuration-file):

```yaml
rtsp: true
rtspAddress: 127.0.0.1:8554
rtspTransports: [tcp]
rtmp: false
hls: false
webrtc: false
srt: false
moq: false
paths:
  dip56:
    source: publisher
```

```bash
ffmpeg -re -stream_loop -1 -i path/to/bus-pan.mp4 -an \
  -c:v libx264 -preset ultrafast -tune zerolatency -g 12 \
  -f rtsp -rtsp_transport tcp rtsp://127.0.0.1:8554/dip56
```

Register this URL privately as `rtsp-local`, then use
`python -m src.backend.camera_probe --source-id rtsp-local --features --duration 20`.
Interrupt the publisher, verify `reconnecting`/`has_frame=false`, restart it and
check for a higher connection ID and fresh frames. To test slow-client behavior,
add `--slow-client-s 0.35`. Aggregate JSON records settings and metrics.

Versions: Python 3.12.10, Ultralytics 8.4.231, PyTorch 2.15.0, torchvision 0.29.2,
OpenCV 5.1.0 (regular/headless wheels 5.1.0.95), NumPy 2.5.5, FastAPI 0.166.0,
Starlette 1.10.0, Pydantic 2.14.4, Uvicorn 0.56.0, websockets 17.4, pytest 9.2.0.

SHA-256:

- Input: `530b8df46d13f3c3057a28a3d4d695db6628930dd6ccb8f18dc156a19dc6d35b`.
- Detector: `0ebbc80d4a7680d14987a577cd21342b65ecfd94632bd9a8da63ae6417644ee1`.
- Pose: `869e83fcdffdc7371fa4e34cd8e51c838cc729571d1635e5141e3075e9319dc0`.

Model weights, test-service binaries, generated clips and private source files are
local ignored files. Another team member reviews the PR before merge; the issue
should retain its open review state until that workflow is complete.
