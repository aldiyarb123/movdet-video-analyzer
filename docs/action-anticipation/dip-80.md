# DIP-80: recovery under capture, decoding and queue failures

Issue: [DIP-80](https://movdet-video-analyzer.youtrack.cloud/issue/DIP-80). Owner: Alikhan.
Related: [DIP-56](dip-56.md) (camera workers, latest-frame capture), [DIP-63](dip-63.md)
(final report, control scenarios), [DIP-52](dip-52.md) (feature extractor quality flags).

DIP-80 adds a fault-injection suite. It runs the real backend components against
controllable fake sources, measures how they react, and writes the DIP-63 control evidence
from the actual run.

- Command: `python -m src.evaluation.failure_controls --out out/controls`
- Code: `src/evaluation/failure_controls.py`
- Tests: `tests/test_failure_recovery.py`
- Evidence:
  - `docs/evidence/dip-63-controls.json`, read by `aa_final`;
  - `docs/evidence/dip-80-failure-recovery.md`, the human-readable report.

## What is real and what is controlled

These run unchanged:

- the FastAPI app (`create_app`), upload validation, `JobManager` and the pipeline processor;
- OpenCV video decoding;
- `CameraManager` with spawned worker processes, `camera_worker`, and `CaptureLoop` with its reconnect logic;
- the DIP-52 `InteractionFeatureExtractor` and `ForecastSession`.

Only two boundaries are replaced:

| Boundary | Replacement | Why |
|---|---|---|
| Camera device (`cv2.VideoCapture` for webcam/RTSP) | `ScriptedCapture`: frames, read failures and open failures scripted per source id | Unplugging hardware on demand is not repeatable in a test |
| YOLO detector (`ultralytics.YOLO`) | `fake_detector()`: returns no detections (optional delay per frame) | No weights download or GPU; detections do not matter for these failures |
| Live pipeline (`CameraPipeline`) in camera scenarios | `ScriptedPipeline` / `SlowPipeline`: a fixed time per frame | Lets the suite set the processing speed |

No trained model, no real recording and no alert data are used. The low-FPS control loads an
**untrained test-fixture GRU** (zero weights, `purpose: test_fixture`). It only shows which
inputs are refused, and its scores are never reported.

## Failures, injection, expectation and recovery

| # | Failure | How it is injected | Expected | How recovery works |
|---|---|---|---|---|
| 1 | Camera disconnection | Spawned worker; `ScriptedCapture("disconnect")` returns `read() == (False, None)` after 8 frames, then the next 2 opens raise (device absent), then streams | Status `reconnecting` with `error_code: source_unavailable`; `read_failures`/`reconnects` counted; frames resume on connection 2 with a new processing `source_id`; no frame of the old connection after recovery; recovery ≤ 3 s; URL credentials never in the status | `CaptureLoop` retries with exponential backoff (test: 0.05 → 0.1 s; defaults 0.25 → 5 s). Each successful open increments `connection_id`. The worker builds a new pipeline for the new connection and drops frames whose connection/epoch is no longer valid |
| 2 | Corrupt input | Uploads through `POST /api/jobs`: zero-length `.mp4`, 64 KiB random bytes named `.mp4`, an MP4 cut at 50 % (index/moov missing), an MJPG AVI cut at 50 % (first frames decode) | Zero-length → HTTP 400 `The file is empty.`; random bytes and cut MP4 → HTTP 422 `The file is not a readable video.`; cut AVI → job `failed` with `Input video is truncated or corrupt: decoded N of 50 frames`; `/api/health` 200 after each; the next intact upload finishes `done` | Upload validation decodes one frame before accepting a file. Decodable but truncated files fail in the job (see *Behaviour change*). A failed job stores its reason and the job thread takes the next job |
| 3 | Low FPS (2 FPS) | (a) A synthetic scene (two people, one backpack) on a **fake clock** at 2 FPS for 8 s into the extractor and `ForecastSession`, with 10 FPS and 1 FPS as controls. (b) `ScriptedCapture("lowfps")` delivering 2 FPS into the real `camera_worker` for 2.6 s | (a) 0 ready candidates; every forecast record is `insufficient_data`; flag `sparse_history`, not perpetual `warmup`; no `time_gap` at 2 FPS (0.5 s is not > `max_gap_s` 0.5); `time_gap` at 1 FPS; the same scene at 10 FPS gives ready candidates. (b) `capture_fps` 1.5–2.5, ≥ 4 frames processed, 0 stale drops, 0 read failures, no `reconnecting` | Nothing has to recover. When the input rate rises, the 3 s windows fill and candidates become ready. A gap above 0.5 s resets the per-track history (`time_gap`) |
| 4 | Queue overflow | In-thread `camera_worker` with production queue sizes: `ScriptedCapture("fast")` (640×480, ~2 ms/frame) and `SlowPipeline` (100 ms/frame); the consumer reads every 0.25 s; `tracemalloc` on | `dropped_capture_frames > 0`; delivered frame ids skip (median gap > 1); every delivered frame younger than `max_frame_age_s` (750 ms); output queue ≤ 1 item; peak traced memory < 64 MB and < 10 % of what an unbounded backlog would hold; the worker stops within 2.5 s | No backlog builds up, so none has to drain: each queue holds one item and `put_latest` replaces the old one |
| 5 | Unaffected service | App with a spawned camera whose source flaps (5 frames per connection, then a read failure), a truncated upload, then a second 150-frame job (detector 10 ms/frame); `/api/health` and `/api/jobs` polled every 20 ms | The camera keeps reconnecting (≥ 3) and is not `failed`; the truncated job fails with its reason; the second job finishes `done`; every `/api/health` and `/api/jobs` answer is 200, ≥ 5 of them while the second job is running; health latency < 1 s; camera stop answers 200 | Camera faults stay inside the camera process. Job faults stay inside one job. The API process does not handle either |

### Carried-over DIP-63 entries

| Entry | Status | Evidence |
|---|---|---|
| Partial or incompatible feature cache | Automated, from the existing test: the suite runs `pytest tests/test_aa_labels_features.py -k cache` and stores the result | `read_feature_cache` rejects partial caches, other schema versions or feature orders, and caches of another recording |
| Person crossing / ID switch | Manual, `passed: null` | Instructions in the evidence file (own recording, `--features-out`, check `possible_id_switch` / `identity_history`) |

### Manual items (`passed: null`)

| Item | Why manual |
|---|---|
| Physical webcam unplug | Needs a USB camera and a person; macOS device handling after re-plugging is not under test control |
| Network RTSP outage | Needs a real RTSP server or network cut; exercises the FFmpeg open/read timeouts (`open_timeout_s` 3, `read_timeout_s` 1.5) |

The evidence file contains step-by-step instructions for each. Results are entered only after
the check has actually been performed.

## Behaviour change: truncated input videos now fail

Before DIP-80, a file whose first frames decode passed upload validation. The pipeline then
processed whatever frames the decoder returned, and the job ended `done` with results for part
of the video, without any warning.

Now `track_video` compares the frames decoded (N) with the container's declared frame count (M,
`CAP_PROP_FRAME_COUNT`):

- the job fails when **M > 0 and N < M − max(5, 5 % of M)**, with the error
  `InputVideoTruncated: Input video is truncated or corrupt: decoded N of M frames`;
- when the container gives no frame count (0 or not finite), the check is skipped and `frames_declared` is `null`;
- `frames_decoded` and `frames_declared` are stored in `tracks.json` and on the job (`GET /api/jobs/{id}`), for successful and truncated jobs.

The tolerance is 5 frames / 5 %, not 2 / 2 %. Phone videos (variable-frame-rate MOV/MP4)
often declare a frame count that is slightly off. Examples:

- M = 100: N = 95 passes, N = 94 fails;
- M = 50: N = 45 passes, N = 44 fails.

The stub processor (`MOVDET_PROCESSOR=stub`) does not decode the whole file and is unchanged.

## Bounded buffering parameters

| Buffer | Bound | Where |
|---|---|---|
| Capture → processing | `queue.Queue(maxsize=1)`; `put_latest` replaces the old frame | `CaptureLoop.frames` |
| Worker → API (frames) | multiprocessing queue `maxsize=1`; old packet replaced (`dropped_output_frames`) | `CameraSession._packets` |
| Worker → API (status) | multiprocessing queue `maxsize=16`, latest replaces oldest | `CameraSession._events` |
| Frame age | frames older than `max_frame_age_s` (default 0.75 s, 0.1–10) are dropped before and after processing (`dropped_stale_frames`) | `camera_worker` |
| WebSocket | one unacknowledged frame per client; closed after `camera_ack_timeout_s` (5 s); send timeout 1 s | `camera_api.py` |
| Latency window | last 120 values for p95 | `camera_worker` |
| Reconnect backoff | `reconnect_min_s` 0.25 s doubling to `reconnect_max_s` 5 s; reset after a good frame | `CaptureLoop.run` |
| Device timeouts (RTSP) | `open_timeout_s` 3 s, `read_timeout_s` 1.5 s | `open_capture` |
| Camera sessions kept | 16 (`max_history`); worker stop `stop_timeout` 4 s, then terminate | `CameraManager` |
| Jobs | 1 worker thread; uploads limited by `MOVDET_MAX_UPLOAD_MB` (2048) | `JobManager`, `Settings` |
| Feature extractor | 64 candidates, 128 tracks, history `history_s` 3 s | `FeatureConfig` |

## Re-running the suite

```bash
.venv311/bin/python -m src.evaluation.failure_controls --out out/controls
```

The command runs for about 10 s and writes:

- `out/controls/<run_id>/results.json` and `out/controls/<run_id>/report.md` (`out/` is ignored by git);
- `docs/evidence/dip-63-controls.json` and `docs/evidence/dip-80-failure-recovery.md`.

The exit code is 1 if any automated control has `passed: false`.

Regenerating merges by scenario. Automated entries are always replaced from the new run. A
manual entry already in `dip-63-controls.json` is kept as it is when its `passed` is `true`/`false`
or its `observed` is filled in. It is only recreated with `passed: null` when it is missing or
still empty (`""` or `not run (manual)`).

Options:

- `--no-evidence` leaves `docs/evidence/` untouched;
- `--skip-existing-tests` does not run the carried-over pytest file, so its record becomes NOT RUN;
- `--evidence-dir DIR` writes the evidence files to another folder.

Each record carries `evidence.{test, command, run_id, timestamp, git_commit, git_dirty}`.
`git_dirty` ignores `docs/evidence/` itself.

The DIP-63 report reads the JSON through `control_results` in `config/aa_final.example.json`.
`aa_final` now renders `passed: true` as PASS, `false` as FAIL and `null` as NOT RUN. Before,
`null` was rendered as FAIL. Only this rendering line changed in DIP-63's report.

Tests: `.venv311/bin/python -m pytest -q tests/test_failure_recovery.py` takes about 12 s. One
module-level run of the suite feeds the per-scenario tests.

## Not covered

- **Physical device unplug** (USB webcam). This is a manual item. The automated control scripts the `VideoCapture` behaviour (read failure, then failed opens) and does not cover the camera driver.
- **Network RTSP outages** (real FFmpeg timeouts, partial packets, DNS failures). This is a manual item.
- Detector or pose model failures (`model_or_processing_failed:*`), alert storage failures and notification delivery are not part of DIP-80.
- Corrupt frames **inside** a stream that still decodes to the declared count (for example damaged MJPEG frames that OpenCV skips or replaces). Only the frame-count rule is checked.
- Memory is measured with `tracemalloc`, which sees Python and NumPy allocations but not native OpenCV/FFmpeg buffers.

## Acceptance criteria → implementation → tests

| Criterion | Implementation | Test |
|---|---|---|
| Suite runs real components with controllable fakes | `failure_controls.py` (`ScriptedCapture`, `ScriptedPipeline`, `fake_detector`, `run_worker`) | all suite tests |
| Camera disconnection | `camera_disconnect` (spawned `CameraManager`) | `test_camera_disconnect_recovers`, `test_camera_disconnect_with_the_dip56_fakes` (reuses `fake_worker`/`FakeCapture` from `tests/test_cameras.py`) |
| Corrupt input: truncated, random bytes, zero-length | `corrupt_input`; `check_complete` / `InputVideoTruncated` in `frame_processing.py` | `test_corrupt_input_is_rejected_or_failed_with_reason`, `test_truncated_avi_job_fails_with_reason_and_counts` |
| Truncation tolerance and unknown counts | `check_complete` (N < M − max(5, 5 % M); None/0 skipped) | `test_truncation_tolerance_is_max_5_frames_or_5_percent`, `test_declared_count_off_by_less_than_tolerance_is_not_flagged`, `test_unknown_declared_count_is_never_truncation`, `test_unknown_container_count_is_not_flagged_and_recorded_as_null`, `test_intact_videos_are_not_flagged_and_record_counts` (MJPG AVI and MP4) |
| Low FPS (2 FPS) | `low_fps` (fake clock + live 2 FPS worker) | `test_low_fps_reports_insufficient_data` |
| Queue overflow | `queue_overflow` | `test_queue_overflow_is_bounded` |
| Unaffected service | `unaffected_service` | `test_service_is_unaffected_by_failures` |
| Records: scenario, fault, expected, observed, recovery, computed passed, evidence | `check`, `record`, `run_all` | `test_generated_json_has_required_fields_and_computed_passed`, `test_passed_is_computed_and_a_failing_check_is_reported` |
| Writes `dip-63-controls.json` compatible with `aa_final` | `write_outputs` | `test_aa_final_reads_the_generated_json` |
| `null` shown as NOT RUN | `aa_final.control_label` | `test_aa_final_renders_null_controls_as_not_run`, `test_aa_final_reads_the_generated_json` |
| Manual items keep `passed: null` with instructions | `MANUAL` | `test_carried_over_and_manual_items` |
| Human-readable report | `report_md` → `dip-80-failure-recovery.md` | `test_generated_json_has_required_fields_and_computed_passed` |

## Limitations

- Results come from scripted sources on one MacBook. Timing values (recovery time, FPS, latency) depend on machine load. The checks use wide bounds, so the absolute numbers are indicative only.
- The camera scenarios replace the detector/feature pipeline with a fixed delay. They show capture, queueing and reconnect behaviour, not detector behaviour on real footage.
- The low-FPS control proves that sparse input is refused (`insufficient_data`). It says nothing about forecast quality. No trained model exists yet.
- The truncation rule relies on the container frame count. A file without a count, or with a count that is already wrong, is not detected.
- On reconnect, a pending alert clip of the old connection is closed with `error_code: source_reconnected` (existing DIP-60 behaviour). The suite does not exercise alerts.
