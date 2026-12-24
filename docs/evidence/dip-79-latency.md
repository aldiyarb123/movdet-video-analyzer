# DIP-79 latency evidence: CPU vs GPU (MPS)

Method and definitions: [docs/action-anticipation/dip-79.md](../action-anticipation/dip-79.md).

> **Diagnostic weights: latency only, no quality claim** (artifact purpose `test_fixture`).
> `results.json` is kept locally (`out/` is git-ignored).

## Run

| Field | Value |
|---|---|
| Date | 2026-12-24 (created_at 2026-12-24T05:55:25Z) |
| Run ID | `20261224T055525Z-512bc6ad` (out/latency/20261224T055525Z-512bc6ad) |
| Commit | `c5a0f740ad02e5c63355cd00e9d4c6fdab80ecd6` (dirty: false) |
| Power | Mains |
| Hardware | Apple M4, 10 cores, 16.0 GB RAM, GPU: Apple MPS (Apple M4); torch threads 8 |
| Software | macOS-26.6.2-arm64-arm-64bit, Python 3.11.18, torch 2.15.0, ultralytics 8.4.231, OpenCV 5.1.0.95, numpy 2.4.6 |
| Model | `diagnostic-latency` diagnostic-latency-v1, weights SHA-256 `86aaa1985f7f…`, purpose `test_fixture` |
| Input | `vtest.avi` (public OpenCV sample), SHA-256 `45cddc9490be…`, 768×576, replayed at 10.0 FPS, 600 frames, warm-up 30 frames; matched input: true |
| Diagnostic weights | Yes: latency only, no quality claim |

## Commands

```bash
python -m src.evaluation.latency_benchmark --video data/vtest.avi \
  --devices cpu,mps --fps 10 --frames 600 --warmup 30 \
  --diagnostic-model --latency-records --out out/latency
```

## Results (from report.md)

| Device | n fc | Frame→forecast median / p95 / max (ms) | n alert | Frame→alert median / p95 (ms) | Proc. FPS | Capacity FPS | Late | > horizon |
|---|---|---|---|---|---|---|---|---|
| cpu | 0 | – / – / – | 0 | – / – | 10.1 | 22.0 | 12/570 | – |
| mps | 0 | – / – / – | 0 | – / – | 10.2 | 17.3 | 13/570 | – |

Stage medians (ms):

| Device | decode_ms | detect_track_ms | pose_features_ms | forecast_ms | gru_forward_ms | gru_inference_ms | alert_ms |
|---|---|---|---|---|---|---|---|
| cpu | 0.32 | 22.51 | 21.85 | 0.02 | – | – | 0.73 |
| mps | 0.65 | 32.55 | 25.59 | 0.03 | – | – | 1.85 |

Not measured: sensor exposure, camera transport, network to the browser, screen display.

## Observations

- Both devices keep up with the 10 FPS replay (processing 10.1 FPS on CPU and 10.2 FPS on MPS).
  The capacity, meaning the most frames per second the pipeline could handle, is 22.0 FPS on CPU
  and 17.3 FPS on MPS.
- On this machine, CPU is faster than MPS for detection/tracking (median 22.51 ms vs 32.55 ms) and
  for pose features (median 21.85 ms vs 25.59 ms).
- The run produced 0 forecasts and 0 alerts on both devices. `vtest.avi` contains no target object
  (backpack, laptop or suitcase), so **this run did not measure frame→forecast or frame→alert
  latency**. Measuring them needs a clip that contains a target object.
