# DIP-79: benchmark frame-to-forecast and frame-to-alert latency on CPU and GPU

Issue: [DIP-79](https://movdet-video-analyzer.youtrack.cloud/issue/DIP-79). Owner: Alikhan.
Parent: DIP-66. Related: [DIP-56](dip-56.md) (camera worker, latency control),
[DIP-58](dip-58.md) (GRU inference, `latency_ms`), [DIP-60](dip-60.md) (alerts),
[DIP-63](dip-63.md) (useful lead time). Evidence: [docs/evidence/dip-79-latency.md](../evidence/dip-79-latency.md).

## What is measured

The benchmark runs the **live camera path** (`CameraPipeline`: YOLO detector and tracker, pose,
DIP-52 features, DIP-58 GRU) and the DIP-60 alert path (`AlertSession` → `AlertStore.ingest`).
The frame source is a replayed video instead of a camera. Every frame gets three timestamps from
**one monotonic clock** (`time.monotonic`):

| Timestamp | Taken | Code |
|---|---|---|
| `frame_arrival` | the frame is decoded **and** its 1/FPS slot has come: the moment it is handed to the processor (the equivalent of `captured_monotonic` in DIP-56) | `run_device` |
| `forecast_issued` | `CameraPipeline.process` returned the packet with the forecasts for that frame | `run_device` |
| `alert_created` | `AlertStore.ingest` returned `created=True` (a **new** alert), before clip buffering | `AlertSession(on_ingest=...)` |

Derived per frame:

- **frame→forecast** = `forecast_issued − frame_arrival`, for frames where the GRU issued at least
  one scored forecast. The pipeline gets `observed_monotonic = frame_arrival`, so this equals the
  existing DIP-58 `latency_ms.capture_to_issue_ms`.
- **frame→alert** = `alert_created − frame_arrival`, only for forecasts that created a new alert.
  Forecasts merged into an existing alert are counted as `grouped_forecasts` and have no alert
  latency.
- **Stage times** reuse the existing fields where possible:
  - `decode_ms` (benchmark);
  - `detect_track_ms`, `pose_features_ms`, `forecast_ms`: the new `stage_ms` of `CameraPipeline`, a
    cheap `perf_counter` split. `forecast_ms` includes packet assembly;
  - `gru_forward_ms`, `gru_inference_ms`: the existing DIP-58 `latency_ms.forward_ms` and `inference_ms`;
  - `alert_ms`: the whole `AlertSession.feed` call, including clip ring buffering.
- **FPS**:
  - `processing_fps` = measured frames / wall time from the first measured arrival to the end of
    the last frame. It is paced, so it is at most the source FPS when the device keeps up;
  - `capacity_fps` = measured frames / total busy time, the rate the device could sustain unpaced.
- **Late frames**: arrival more than one frame interval after the frame's slot. A live DIP-56 worker
  would have dropped or aged these frames. The replay processes every frame so the input stays
  matched, and `dropped` is always 0.
- **`latency_exceeds_horizon` share**: scored forecast records whose DIP-58 data quality says the
  latency used up the horizon.

**Telegram (DIP-73) is not part of alert latency.** The benchmark builds its alert session with
`notifier=None`. In production the notifier only enqueues and delivers on a background thread.

**Not measured:**

- sensor exposure and camera transport/driver buffering (before the frame reaches the process);
- decode of a live RTSP stream;
- JPEG preview encoding and WebSocket delivery to the browser;
- browser rendering and screen display;
- clip encoding (asynchronous) and Telegram delivery.

DIP-56 measures the browser side separately (`camera_probe`, ACK latency).

## Matched input

Every device gets **the same frames in the same order with the same timestamps and FPS**:

- `replay_frames` decodes the video and keeps the first frame at or after each 1/FPS tick, so the
  selection is deterministic;
- detector, tracker, pose, feature, anticipation and alert settings are identical; only `device`
  changes. It applies to YOLO, pose and the GRU;
- a fresh pipeline (tracker state) and a fresh temporary alert store are used per device;
- `results.json` stores a digest of the `(frame_id, timestamp_s)` sequence per device, and
  `matched_input: true` means all digests are equal.

Unavailable devices (no MPS/CUDA, or PyTorch/ultralytics missing) are listed as
`{"status": "skipped", "reason": "<code>"}`. They are never silently dropped.

## Statistics

- **Median and nearest-rank p95.** This is the same p95 as the DIP-56 camera metrics; the function
  `percentile95` is reused. Mean and max are also given.
- **Warm-up.** Forecasts start only after the feature history is full (`history_s`, 3 s by default),
  and the first GRU calls can be slow (for example MPS kernel compilation). Therefore:
  - frames before the first forecast are `history_fill`;
  - the next `--warmup` frames are warm-up;
  - both are excluded from every statistic;
  - alerts created in that period are counted as `created_during_warmup`.
- **Sample size.** It is reported for every metric (`count`, `stage_samples`, `frames.measured`).
  A metric with no samples shows `null`, never 0.

## Command

```bash
# trained artifact (default: the active DIP-69 model)
python -m src.evaluation.latency_benchmark --video <clip.mp4> --devices cpu,mps \
    --fps 10 --frames 600 --warmup 30 --model-id action-gru-v1 --out out/latency --latency-records

# diagnostic weights so alerts occur (no trained model needed)
python -m src.evaluation.latency_benchmark --video <clip.mp4> --devices cpu,mps \
    --fps 10 --frames 600 --warmup 30 --diagnostic-model --out out/latency --latency-records
```

| Option | Default | Meaning |
|---|---|---|
| `--video` | required | input file; only its name, SHA-256, resolution, FPS and frame count are stored |
| `--devices` | `cpu,mps` | subset of `cpu`, `mps`, `cuda:0` |
| `--fps` | 10 | replay rate (1..30) |
| `--frames` | 600 | frames to replay |
| `--warmup` | 30 | frames excluded after the first forecast |
| `--model-id` | active model | installed artifact; `--allow-test-fixture` accepts a test fixture (diagnostic) |
| `--diagnostic-model` | off | builds a temporary zero-weight GRU with the **default architecture** (2×128, same compute) and a pickup-biased head, so forecasts and alerts occur |
| `--horizons` | `1.0` | forecast horizons |
| `--latency-records` | off | also write DIP-47 `latency-<device>.jsonl` |
| `--out` | `out/latency` | output root (git-ignored) |

Whenever the artifact is not `purpose=trained` (diagnostic model or test fixture), `results.json`
has `"diagnostic": true` and `"note": "diagnostic weights: latency only, no quality claim"`, and
`report.md` starts with that note. Alert counts then say nothing about detection quality.

The first run downloads `yolo11n.pt` and `yolo11n-pose.pt` (ultralytics), as any pipeline job does.

## Output

`out/latency/<run_id>/` (aggregates and IDs only; no frames, images or video):

- `results.json`, with `format_version: dip-79-latency-v1`:
  - `run_id`, `created_at`, `git` (commit, dirty);
  - `hardware`: CPU model, cores, RAM, GPU/MPS/CUDA, OS, Python, torch, ultralytics, OpenCV, NumPy,
    torch threads;
  - `model`: model ID, version, weights SHA-256, purpose, architecture;
  - `input`: name, SHA-256, resolution, native FPS and frames, replay FPS, replayed frames;
  - `matched_input`, `settings` (all analysis settings, FPS, frames, warm-up, clock and timestamp
    definitions), `diagnostic`, `note`;
  - `results[]`, one entry per device: `frames`, `frame_to_forecast_ms`, `frame_to_alert_ms` (each
    `count`/`mean`/`median`/`p95`/`max`), `alerts`, `stage_median_ms`, `stage_samples`,
    `processing_fps`, `capacity_fps`, `forecasts`, or `skipped` with `reason`.
- `report.md`: hardware/model/input summary and a CPU vs GPU table.
- `latency-<device>.jsonl` (optional): one DIP-47 latency-measurement record per scored forecast,
  `{"request_id": <forecast_id>, "system_latency_ms": <frame→forecast>}`, after warm-up.

## How DIP-63 uses it

DIP-63 computes **useful lead time = video lead time − median end-to-end latency**. Point
`latency_records` in `config/aa_final.example.json` to `out/latency/<run_id>/latency-cpu.jsonl` (or
the device used in the demo), and `aa_final` reads the median of `system_latency_ms`. A frame with
several candidates contributes one record per forecast. Use the `results.json` per-frame median
when that weighting matters.

## Acceptance criteria

| # | Criterion | Implementation | Tests (`tests/test_latency_benchmark.py`) |
|---|---|---|---|
| 1 | Timestamp frame arrival, prediction and alert | `run_device` (one clock), `CameraPipeline.stage_ms`, `AlertSession.on_ingest` | `test_timestamps_use_the_injected_monotonic_clock`, `test_alert_latency_counts_only_new_alerts_and_excludes_telegram` |
| 2 | Median and p95 latency and FPS | `summarize` (reuses DIP-56 `percentile95`), `device_result` | `test_median_and_nearest_rank_p95` (small n, ties), `test_empty_sample_has_no_statistics`, `test_warmup_is_excluded_and_sample_sizes_are_reported`, `test_warmup_starts_at_the_first_forecast_after_history_fill`, `test_slow_device_reports_late_frames` |
| 3 | CPU/GPU with matched input | `replay_frames`, one settings dict, input digest; skipped devices reported | `test_matched_input_every_device_gets_identical_frames`, `test_unavailable_device_is_reported_as_skipped`, `test_real_device_check_reports_a_reason_for_missing_cuda` |
| 4 | Save hardware, model version, sample size, settings and results | `results.json`, `report.md` | `test_results_json_records_run_metadata_and_diagnostic_flag`, `test_trained_artifact_is_not_marked_diagnostic` |
| 5 | Only aggregates, DIP-47 compatible records | output writer | `test_outputs_contain_aggregates_and_ids_only` (schema-validated JSONL, no image bytes, temp alert store removed) |
| 6 | Real pipeline path | `CameraPipeline` + diagnostic GRU + `AlertSession` | `test_real_camera_pipeline_with_diagnostic_gru_produces_forecasts_and_alerts` (PyTorch GRU, fake detector/pose) |

## Limitations

- **Replay, not a live camera.** Capture/transport latency of a real webcam or RTSP stream is not
  included; DIP-56 covers the browser side.
- **Every frame is processed.** A device slower than the replay FPS shows late frames instead of
  the DIP-56 drop behaviour, so that every device sees the same input.
- **Diagnostic runs.** They measure the latency of the alert path with forced forecasts; alert
  counts are not quality evidence.
- **Content dependence.** Results depend on the video content: the number of people/objects drives
  pose and GRU batch sizes. Compare devices only within one run.
- **MPS.** MPS shares memory with the CPU, and timings vary with thermal state and power mode.
  Run on mains power and record it.
