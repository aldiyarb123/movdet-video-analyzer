# DIP-52 verification

Branch: `DIP-52-pose-interaction-features`.
Base: `0a8027a` from the DIP-49 branch / PR #22, pending its team review.

## Automated checks

Command: `python -m pytest -q` from the repository root.

Result: **140 passed, 1 skipped**, 4.07 s. The skipped existing optional detector
test requires ML dependencies/weights in that test environment. Real weights were
checked separately below. The existing Starlette/httpx deprecation warning remains.

Test environment: Python 3.12.10, pytest 9.2.0, FastAPI 0.166.0, NumPy 2.5.4,
regular OpenCV 5.0.0.93. CI uses the headless wheel from `requirements.txt`.

The 47 added test cases cover:

- Stationary targets, current pose-to-track association, ambiguous/overlapping
  people, both participants and deterministic candidate ordering.
- Normalized coordinates, zero motion/contact distance, positive closing speed,
  low confidence, missing poses/detections and boolean missing-data masks.
- Warmup, left padding, immutable snapshots, 30/12/5 FPS input sampling, frame-time
  jitter, sparse history, gaps, resolution changes and suspected ID discontinuities.
- Recovery after an ID warning; bounds under prolonged ID churn, many candidates
  and empty scenes; invalid source/geometry/order/configuration handling.
- Identical prefix features with changed continuations/durations; no callback
  before its actual input frame or after a future decoder read.
- Identical file and direct-frame processing for the SAME frames, observations
  and timestamps; optional/sampled pose inference and class-name compatibility.
- CLI schema/frame/end cache output, cancellation leaving an incomplete cache,
  real decoder/pipeline/HTTP API export, legacy reports/boxes and invalid/stub requests.
- All existing baseline, frame processing, extraction, API and export tests.

CLI help was also checked with `python -m src.vision.detector_tracker --help`.
OpenAPI was regenerated with `python -m src.backend.export_openapi docs/api/openapi.json`.

## Real YOLO11n / YOLO11n-pose / ByteTrack integration

Input: the previously generated public `bus-pan.mp4` fixture, 24 frames at 12 FPS,
640×480. It is a synthetic pan of Ultralytics' public `bus.jpg` sample, not a
surveillance recording or a pickup/handover evaluation set.

The direct Python test configured `target_classes=["bus"]` to exercise interaction
geometry on an actually detected object in this fixture. Production/API defaults
remain laptop/backpack/suitcase. This diagnostic setting does not make a bus a
valid handover object or demonstrate action accuracy.

| Check | Observed result |
|---|---|
| Detector/tracker | 24 input frames, 4 accumulated tracks |
| Sampling/export | 20 feature frame records and a complete end record |
| Pose/track association | Up to 3 matched human poses |
| Candidates | Up to 9 rows including temporarily retained inactive histories |
| Feature contract | 149 values and 149 masks per row; all values finite |
| Causality with real weights | 5 feature records from the shared first 6 frames identical across 10-frame and 8-frame videos; later frames replaced with black images |

Pipeline elapsed time: 9.521 s including initial model loading/download. This short
file run does not measure steady-state camera FPS, capture latency or action quality.

Versions: Ultralytics 8.4.184, PyTorch 2.14.1, OpenCV 5.0.0, NumPy 2.5.4; CPU.

Input SHA-256:
`530b8df46d13f3c3057a28a3d4d695db6628930dd6ccb8f18dc156a19dc6d35b`.

Pose weights SHA-256:
`869e83fcdffdc7371fa4e34cd8e51c838cc729571d1635e5141e3075e9319dc0`.

Local ignored outputs: `out/dip-52-smoke/pipeline/features.jsonl`, reports,
prefix-check videos and `out/dip-52-smoke/verification.json`. Raw videos and weights
are not part of the commit.

To repeat integration with your own video, run the CLI in
[DIP-52](../action-anticipation/dip-52.md#run-on-a-file). For the prefix check, create
two recordings with identical decoded prefix frames and different continuations,
use the same `source_id` and settings, collect `on_features` in `track_video`, and
compare the emitted prefix records. Independently encoded videos may have different
decoded pixels even when they look similar; the local check used MJPG frames.

## Acceptance and review boundary

The implementation supplies current-frame pose association, one/two-person object
features, bounded histories, quality states, cache/API output and a shared extractor.
The proposed `interaction-v1` contract needs review with Alikhan for DIP-47/DIP-53.
Another team member reviews the PR before merge under `CONTRIBUTING.md`.

These checks establish integration and causality. Action training/evaluation,
live-source reconnection, GRU inference and alerts retain their own task criteria.
