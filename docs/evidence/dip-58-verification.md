# DIP-58 verification

Date: 10 December 2026 (Asia/Almaty). Branch: `DIP-58-gru-inference`.
Base: `3b4ff21` from the camera worker branch / PR #24.

## Readiness

No DIP-57 training branch/release or trained GRU artifact was available when this
work was prepared. The agreed scope is the functioning integration and artifact
handoff. **No trained action-prediction quality or real trained-model camera result
has been verified.** Production loading rejects explicit test fixtures and missing
weights instead of generating substitute predictions. The issue stays open for
artifact delivery, team review and validation with the actual trained model.

## Automated checks

Command: `python -m pytest -q`.
Result: **204 passed, 1 skipped**, 14.66 s, with the existing Starlette/httpx
deprecation warning. The skipped existing detector smoke test needs local YOLO
weights; the new GRU tests run with actual PyTorch tensors/forward passes. Vision
detections/poses in the new file/camera/API integration tests are deterministic
synthetic fixtures, separate from the real vision checks already recorded in DIP-56.

The 33 new cases cover:

- Ordered schema/feature validation, normalization, supported horizons/labels,
  architecture restrictions, checksums and missing/incompatible artifacts.
- Public model-ID/path restrictions, 503 for absent models without starting a job
  or camera, and production rejection of untrained test fixtures.
- Actual restricted checkpoint loading once per artifact/device, strict tensor
  shapes and repeated deterministic CPU execution.
- Warmup, lost objects, missing poses, single-person handover rejection, below
  threshold, no event, noncausal windows, source changes/rewinds and expired live
  horizons as distinct outcomes.
- Nonconstant randomly initialized **test-only** models for shared-prefix
  invariance, file/camera agreement and CPU/MPS numerical agreement (atol 1e-5).
- Complete HTTP forecast NDJSON including actual warmup and later forward passes;
  cancellation without a complete end record.
- Unavailable CUDA rejection without silently selecting another device.

CI adds a CPU GRU integration job that installs PyTorch and runs both new test
modules; the standard test job still runs with only the base dependencies and
skips the optional PyTorch runtime module. No binary fixture weights are committed.
OpenAPI was regenerated (18 HTTP paths), including 503 model/device errors.

## CPU and MPS computation measurements

Hardware: **Apple M1 Pro, 16 GiB RAM, macOS 26.2 arm64**, Python 3.12.10,
PyTorch 2.15.0. The standalone benchmark ran devices sequentially after automated
tests had finished. There were five warmup iterations and 50 measured iterations
per batch. Device work was synchronized before timing completion.

Model: 2 unidirectional GRU layers, hidden size 128, 30 steps, 298 inputs,
one horizon and three labels. Weights were randomly initialized and explicitly
exported as `purpose=test_fixture`. Inputs were finite synthetic ready windows;
this measures computation only. Neither scores nor predicted actions are used
as evidence of correctness or quality. No camera/YOLO processing is included.

| Device | Candidates/batch | Forward p95 (ms) | Encoding + inference p95 (ms) |
|---|---:|---:|---:|
| CPU | 1 | 1.02 | 1.44 |
| CPU | 16 | 2.97 | 9.64 |
| CPU | 64 | 10.66 | 36.68 |
| MPS | 1 | 5.62 | 6.36 |
| MPS | 16 | 10.90 | 18.20 |
| MPS | 64 | 15.54 | 42.09 |

The small GRU was faster on CPU in these runs, so CPU remains the default for it;
YOLO can independently use MPS. This is hardware/workload-specific, not a general
GPU performance claim. CUDA hardware was unavailable and no CUDA timing is claimed.
Full camera-to-forecast/display latency with the trained model remains unmeasured.
The runtime exposes inference, whole-frame processing and live read-return-to-issue
timings for that later check. Raw reports: [dip-58-gru-benchmark.json](dip-58-gru-benchmark.json).

## Repeat after Alikhan delivers the trained artifact

1. Review the proposed [contract](../action-anticipation/dip-58.md) and export the
   actual flat state_dict with train-only normalization, data/split/run references,
   label/horizon ordering, validation thresholds and temperature.
2. Install under the configured private model root. Confirm inventory/preflight
   accepts it and deliberately mismatched settings/weights/device are rejected.
3. Run a held-out file through the real pipeline and inspect complete `/forecasts`
   NDJSON. Run the same frames/windows through the online runtime; compare scores,
   actions, source times and quality states, excluding wall-clock issue/timing fields.
4. Repeat the camera/RTSP test with the trained artifact, measuring read-return,
   inference, JPEG/WS/client latency, dropped frames and useful remaining horizon.
   Verify reconnect resets histories, lost visibility suppresses forecasts and late
   outputs expire. Keep observation time and actual issue time separate.
5. Independent evaluation must measure pickup/handover quality, useful lead time,
   false alerts/hour and baseline comparison on held-out data. Do not infer these
   from unit tests, throughput numbers, raw softmax scores or public bus fixtures.

Tracked files contain code, schemas, examples and aggregate timings only. Local
ignored `out/dip-58-smoke/` holds synthetic checkpoint binaries/reports. The trained
artifact and the frontend/alert work retain their separate task requirements.
