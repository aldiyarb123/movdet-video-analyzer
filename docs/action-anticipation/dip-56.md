# DIP-56: webcam and RTSP worker

Issue: [DIP-56](https://movdet-video-analyzer.youtrack.cloud/issue/DIP-56).
Owner: Aldiyar. Branch: `DIP-56-camera-rtsp-worker`, based on DIP-52 while its
review is pending. Merge DIP-49, then DIP-52, then this change.

## Behavior and boundaries

One configured webcam or RTSP source runs in a spawned process, separate from the
finite file-job executor. Inside the process, a capture thread keeps reading while
the shared DIP-49 detector/tracker and optional DIP-52 pose/features process the
most recent available frame. A native decoder stall cannot block the API loop.

```text
webcam / RTSP -> capture thread -> latest BGR frame (capacity 1)
                                   -> YoloFrameProcessor
                                   -> optional PoseFeatureProcessor
                                   -> JPEG + matching observations (capacity 1)
                                   -> parent latest packet
                                   -> WebSocket: at most one unacknowledged frame/client
```

No camera footage is stored. This task supplies observations, poses and interaction
quality metadata; trained forecasts and alert persistence follow in DIP-58/DIP-60.
Camera processing uses `backend=yolo` regardless of the finite-job
`MOVDET_PROCESSOR` setting. It preserves stationary objects as prediction inputs.
The finite-job motion-filter settings do not filter live observations.

Use **one API process** (`--workers 1`, the default). The camera registry/session
manager is process-local. Multiple API workers would each own a separate manager.
The current application is intended for a local/trusted deployment; the source
registry and browser Origin check do not replace application authentication.

## Setup and start

From the repository root:

```bash
pip install -r requirements.txt -r requirements-ml.txt
cp config/cameras.example.json config/cameras.local.json
# Edit the copied file: remove the example entrance or replace its placeholder URL.
uvicorn src.backend.app:app --host 127.0.0.1 --port 8000
```

If the registry file is absent, `webcam-0` (device 0) remains available. Reading the
registry or listing sources does not open a camera. Set `MOVDET_CAMERA_SOURCES`
to another private JSON path if necessary. This environment variable is read when
the app is created; restart after editing the registry. `.env` is not loaded
implicitly by this application; export values or use Uvicorn's `--env-file .env`.

RTSP userinfo/query tokens belong only in the private server file. URLs are never
accepted by the public start request, returned by source/status/WS endpoints, or
included in exception messages. Native FFmpeg/OpenCV stderr is suppressed in the
child worker because decoder messages may include private URLs. Errors use fixed
codes such as `source_unavailable`. Keep source labels free of credentials too.
Private JSON files are excluded from Git and Docker build contexts; mount them
read-only when configuring a container.

Use the host Python process for the Mac webcam and allow camera access in macOS.
Docker Desktop does not provide this host AVFoundation device through device 0.
RTSP works through a reachable network URL in a container. The image preloads
detector and pose weights; private source files must be mounted separately.

```bash
curl http://127.0.0.1:8000/api/cameras/sources
curl -X POST http://127.0.0.1:8000/api/cameras \
  -H 'Content-Type: application/json' \
  -d '{"source_id":"webcam-0","device":"cpu","settings":{"classes":["person","backpack","laptop","suitcase"],"features":{"enabled":true}}}'
# Save the returned id as CAMERA_ID.
curl http://127.0.0.1:8000/api/cameras/CAMERA_ID
curl -X POST http://127.0.0.1:8000/api/cameras/CAMERA_ID/stop
```

Apple Silicon may use `device=mps`; CPU is the portable default. A missing model,
unsupported device or inference failure ends the session with a structured failure.
Models initialize in the worker; this may take several seconds on the first start.
No stale warmup frame is delivered just because model initialization finished.

HTTP endpoints are generated in [OpenAPI](../api/openapi.json). Unknown source or
session: 404. Starting while another camera is active: 409. Invalid settings: 422.
Start returns 201 while the worker is still starting. Poll status or subscribe to
the stream; 201 does not establish that the source is already producing frames.

## Lifecycle and freshness

States: `starting`, `connecting`, `streaming`, `reconnecting`, `stopping`, `stopped`,
`failed`. A connection becomes streaming only after a processed frame is published.
Status includes `stale`, `has_frame`, structured `error_code` and metrics.

- Only one active source; at most 16 recent session statuses and 4 WS clients.
- Capture and outgoing process queues each hold one image/packet; replacements
  increment drop counters. Parent keeps one latest packet. There is no replay queue.
- Frames older than `max_frame_age_s` (default 0.75 s since OpenCV read-return)
  are rejected before and after inference and when a client asks for the latest.
  `stale=true` clears the live-view claim even if a native call has not failed yet.
- A read/open failure clears queued frames, emits `reconnecting`, and retries with
  exponential backoff (defaults 0.25–5 s). FFmpeg open/read timeouts are requested
  through OpenCV. Driver/backend support varies; process isolation is the final
  cleanup boundary. Webcam size and decoder buffer settings are best effort.
- Reconnect increments `connection_id` and creates new detector, tracker and
  feature histories. An epoch fence rejects a result from the disconnected source.
  `frame_id`, delivery `sequence` and the monotonic session clock keep increasing.
  Stop/start creates a new session ID. Never carry tracks/windows across connections.
- Stop is idempotent: signal cancellation, wait up to 4 s, terminate then kill if
  necessary, join the supervisor and close queues. `forced_stop` reports escalation.
  Application lifespan shutdown stops camera workers as well as finite jobs.
- Native decoder/sensor buffers are outside the application's queue bound. A frame
  freshly returned by OpenCV can still contain an older exposure. This worker does
  not claim to remove latency already present in the source or driver.

Limits and timeout ranges are validated in `CameraStart` / OpenAPI. A frame may be
as large as 3840×2160 BGR; preview encoding defaults to at most 960 px on its longest
side. Keep the source resolution/FPS appropriate for the inference hardware.

## WebSocket contract and handoff to Asylkhan (DIP-59)

Connect `ws://127.0.0.1:8000/api/cameras/CAMERA_ID/stream` **after** starting via
HTTP. Re-subscribing does not start another worker. Browser Origin must be in
`MOVDET_CAMERA_ALLOWED_ORIGINS`; localhost/127.0.0.1 ports 5173, 8000 and 8080 are
included by default. CLI clients without Origin are supported. The nginx API
proxy forwards WebSocket Upgrade headers.

There are two JSON message types:

1. `status`: the camera status object plus `type="status"`, on a change and every
   0.5 s. Status heartbeats continue while waiting for a frame acknowledgement.
2. `frame`: one JPEG and its **same-frame** observations. Fields include:

| Field | Meaning |
|---|---|
| `camera_id`, `camera_source_id` | Session ID and private-registry public source ID |
| `source_id`, `connection_id` | `SESSION/connection-N` observation namespace; tracker/history boundary |
| `sequence`, `frame_id` | Published-frame sequence and original capture-frame ID; gaps are intentional |
| `timestamp_s`, `timestamp_source` | Monotonic seconds since capture loop start; `capture_monotonic` |
| `captured_at`, `published_at` | UTC read-return and encoding publication time; diagnostic wall clock |
| `width`, `height` | Original processed image size |
| `preview_width`, `preview_height` | JPEG size after proportional downscaling |
| `jpeg_base64`, `image_format` | JPEG bytes encoded in base64; `jpeg` |
| `detections` | Current DIP-49 boxes `[x1,y1,x2,y2]`, class/confidence and optional tracker ID |
| `poses` | Current sampled DIP-52 poses/keypoints in original coordinates |
| `interactions`, `data_quality`, `feature_sampled` | Current interaction readiness/quality; no trained action score |
| `delivery_skipped` | Published frames skipped since this client's preceding delivered frame |
| `fresh_for_ms` | Remaining server freshness budget at serialization, before network transit |
| `metrics`, `latency_origin`, `sensor_timestamp_available` | See the measurement definitions below |

After decoding and drawing both image and overlays, send:

```json
{"type":"ack","sequence":17,"frame_id":43,"connection_id":1}
```

The exact three integers come from that frame. Only one frame is in flight per
client. After ACK the next packet is the most recent available; intermediate
frames are skipped. Missing ACK closes the connection after 5 s; a blocked send
times out after 1 s. Invalid/future or mismatched ACKs close with 1008. Duplicates
for already retired frames have no effect. Reconnect retires an outstanding frame;
the next connection's frame starts a new acknowledgement. Terminal statuses are
followed by close 1000. A viewer disconnect leaves the worker running; use `/stop`.

Viewer implementation requirements:

- Decode `jpeg_base64`; draw this JPEG and its detections/poses together. Do not
  combine it with independently received video, final file-job tracks or old poses.
- Use `sx=rendered_image_width/width`, `sy=rendered_image_height/height`, and add
  the actual image's letterbox offsets. Boxes are `xyxy`, unlike file API `xywh`.
  Drawing onto a canvas with JPEG pixel dimensions uses `preview_width/width`
  and `preview_height/height` before any CSS scaling.
- Clear overlays on connection change, stop, failure, stale status, WS close or
  heartbeat loss. Expire a displayed frame locally within its `fresh_for_ms`
  budget, using `performance.now()` from receipt. This local timer cannot subtract
  unknown network transit; never present the budget as a sensor-age guarantee.
- Empty detections are a valid result. `track_id=null`, missing poses, warmup and
  other quality flags must not be replaced with fabricated objects/predictions.
- Serialize decode/draw work; ACK after completing it. Do not ACK immediately on
  receipt and then accumulate decode jobs. Start/stop remains an explicit HTTP action.

## Measurements and repeatable probe

```bash
python -m src.backend.camera_probe --source-id webcam-0 --device cpu \
  --features --duration 20 --out out/dip-56-webcam.json
# Same API path for an RTSP source registered as "entrance":
python -m src.backend.camera_probe --source-id entrance --features --duration 20
# Simulate a slow decoder/viewer without building a queue:
python -m src.backend.camera_probe --source-id entrance --slow-client-s 0.35
```

The probe opens a real HTTP session/WS connection, decodes JPEGs, checks dimensions,
monotonic frame/sequence/time, connection namespace and in-frame boxes, then sends
the exact ACK. It saves **aggregate JSON only**, stops the session in `finally`,
and never writes images. CPU/MPS choice and source ID are explicit. Use the probe
on the same host as the server when recording the hardware report.

| Metric | Definition |
|---|---|
| `capture_fps`, `processing_fps` | Cumulative counts / session elapsed time, including startup and outages |
| probe `delivered_fps` | Inter-frame delivery rate after the first decoded frame; startup reported separately |
| `pipeline_latency_ms` | OpenCV read-return to inference/pose/JPEG publication in the worker |
| `ack_latency_ms` | OpenCV read-return to acknowledgement arrival at the API, after client decode/draw |
| `pipeline_p95_ms`, `ack_p95_ms` | Nearest-rank p95 over the last at most 120 corresponding samples |
| probe `received_pipeline_p95_ms` | p95 over pipeline times of all received frames in that run |
| `last_frame_age_ms` | Current server monotonic age of the latest packet, or null when cleared |
| `dropped_capture_frames` | Replaced queued capture frames, including while the model initializes |
| `dropped_stale_frames` | Rejected stale/disconnected inference inputs or results |
| `dropped_output_frames` | Replaced worker output packets; publication snapshot can lag one replacement |
| `ack_samples` | Valid ACK count across clients; p95 represents participating client behavior |

`latency_origin="opencv_read_return"`, `sensor_timestamp_available=false` are
explicit. Capture -> worker -> network -> decode -> ACK is measured on the server's
monotonic clock, without comparing unsynchronized client/server wall clocks. The
probe decodes but does not render; its ACK measurement excludes display scanout
and includes the ACK return trip. No sensor-to-display latency claim is made.

Actual results, hardware and remaining verification limits:
[DIP-56 verification](../evidence/dip-56-verification.md).

Implementation references:
[OpenCV capture properties](https://docs.opencv.org/4.x/d4/d15/group__videoio__flags__base.html),
[FastAPI WebSockets](https://fastapi.tiangolo.com/advanced/websockets/),
[websockets asyncio client](https://websockets.readthedocs.io/en/stable/reference/asyncio/client.html).

## Defense explanation

"I isolated live capture from finite video jobs and separated camera reading from
inference. Under load the system discards intermediate frames and processes the
latest one. Every JPEG is packaged with the observations computed from that exact
frame. Reconnect resets identities and histories; stale or disconnected frames
cannot reappear. Client acknowledgements bound delivery backlog, and measured FPS,
drops and read-return-to-ACK latency show the actual behavior on our hardware."
