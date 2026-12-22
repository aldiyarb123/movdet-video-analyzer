# DIP-58: GRU inference for files and cameras

Issue: [DIP-58](https://movdet-video-analyzer.youtrack.cloud/issue/DIP-58).
Owner: Aldiyar. The frame, feature, camera and initial inference PRs are merged.
The follow-up branch `DIP-58-team-integration` starts from `main` with the merged
DIP-53 cache, DIP-47 contracts and DIP-57 training implementation.

## Current delivery

The inference integration, artifact validation, file/API output and live-frame
metadata are implemented. DIP-57 training code is merged and its train/export/runtime
boundary is tested. **A real-data trained model has not been delivered.**
This delivery prepares integration and the artifact handoff. No usable prediction
accuracy or trained end-to-end result is claimed.
Production forecasts remain disabled by default. Missing weights produce an
explicit error; synthetic test fixtures are rejected by production loading.

```text
current frame -> shared detector/tracker -> DIP-52 pose/features + bounded window
             -> ForecastSession -> normalize values + concatenate masks
             -> unidirectional ActionGRU -> per-horizon scores + quality states
file: forecasts.jsonl -> GET /api/jobs/{id}/forecasts
camera: same frame's forecasts + JPEG/boxes -> existing acknowledged WebSocket
```

The runtime imports PyTorch only when inference/device validation is requested.
One loaded model is reused per artifact/device in each process; the cache holds
at most two entries. A new connection gets a new feature/forecast session, while
the isolated worker can reuse the same weights. GRU hidden state starts at zero
for every candidate window; it is not carried across people, files or connections.

## Artifact contract and handoff to Alikhan

Provide a directory such as `models/anticipation/action-gru-v1/` containing:

```text
manifest.json     UTF-8 metadata, validated against motionscope-gru-v1
weights.pt        flat float32 state_dict for ActionGRU, not a model/optimizer pickle
```

Install an artifact through the API instead of copying it by hand: `POST /api/anticipation/models`
validates it (feature contract, class order, SHA-256) and `POST /api/anticipation/models/{id}/activate`
makes it the model used when `anticipation.model_id` is omitted. Rollback and the full flow are in
[DIP-69](dip-69.md). Copying a directory into `models/anticipation/` still works for an explicit `model_id`.

The formal contract is [gru-artifact.schema.json](gru-artifact.schema.json).
[gru-manifest.example.json](gru-manifest.example.json) is deliberately marked
`purpose=test_fixture` with synthetic normalization/provenance; it is not a trained
artifact. Replace those entries with real training outputs before declaring
`purpose=trained`. That declaration identifies artifact intent; validation metrics
and independent evaluation are still required to establish quality.

| Metadata | Required agreement |
|---|---|
| Version | `format_version=motionscope-gru-v1`, immutable `model_version` |
| Features | `schema_version=interaction-v1`, exactly 149 ordered `FEATURE_NAMES` |
| Extractor | Complete `FeatureConfig`, pose model/confidence, detector model/confidence and tracker |
| Normalization | 149 train-only means/stds; finite float32-compatible values; std >= 1e-6; constant features use std=1 |
| Architecture | `gru-window-v1`, input layout `normalized_values_then_masks`; 1–4 layers, hidden size 1–512; default 2 layers × 128 |
| Labels | Ordered permutation of `none`, `pickup`, `handover`; the head follows this order |
| Horizons | Sorted unique subset of 0.5/1/2 s; request only trained heads |
| Scores | Positive temperature per head; pickup/handover thresholds selected on validation |
| Identity | GRU weights SHA-256, data/split/run identifiers |
| Handover | `receiver_first_contact_during_confirmed_transfer`; completion is separate |

The proposed architecture is available in `src/vision/gru_model.py` for training:
`ActionGRU(hidden_size=128, num_layers=2, horizons=1, labels=3)`. It uses a
batch-first, unidirectional GRU and the last output followed by a linear head,
producing `[batch, horizons, labels]` logits. Inputs are `[batch, steps, 298]`:
149 standardized values then 149 boolean-mask channels converted to float32.
Missing values become zero **after** normalization; their mask channel remains 0.
Use `encode_windows` from `anticipation_artifact.py` in training and evaluation too.

Steps come from `FeatureConfig.steps`, normally 30 rows at 10 Hz over about 3 s.
No future filling/interpolation or future giver/receiver IDs are added. Samples
keep the actual timestamps/deltas already present in DIP-52. Split original
sessions/people before windows; fit normalization on train only. Thresholds and
temperature belong to validation; leave the final test untouched.

Export after actual training:

```python
import torch
# model is the trained ActionGRU, using the agreed input/label/horizon order.
torch.save(model.state_dict(), "trained-state.pt")
# Write metadata.json with real normalization, provenance and validation settings.
```

```bash
python -m src.vision.export_gru --checkpoint trained-state.pt \
  --metadata metadata.json --out models/anticipation/action-gru-v1
```

The exporter validates shapes/metadata, writes CPU float32 tensors, records the
checksum and refuses to replace an existing directory. Loading uses explicit
`torch.load(..., weights_only=True)` and strict tensor-key/shape checks. Runtime
feature settings must match the manifest; unavailable devices never silently
fall back. This format is a proposed integration contract for team review, not
an assertion that a model has already been trained on real videos. The merged
DIP-57 trainer now uses this shared model/exporter directly. See
[DIP-57](dip-57.md) for data-origin guards and immutable content-based run IDs.

Record detector/pose weight hashes, dependency versions, seed, learning curves,
validation/calibration evidence and baseline comparison in the referenced training
run/data manifest. Runtime checks detector/pose names and settings and the GRU
checksum; it does not certify the training data or byte-verify the vision weights.

## Configure and run

```bash
pip install -r requirements.txt -r requirements-ml.txt
export MOVDET_ANTICIPATION_MODELS=models/anticipation
MOVDET_PROCESSOR=pipeline uvicorn src.backend.app:app --host 127.0.0.1 --port 8000
```

Private artifacts are excluded from Git and Docker build contexts. Mount the model
directory read-only in a container and set the environment variable to its mounted
path. No trained GRU weights are bundled in the image or repository.

`GET /api/anticipation/models` returns source-independent model IDs and availability.
`metadata_valid` means manifest/checksum validation passed, not that tensor loading
or accuracy was verified. Weights deserialize on first worker use. With no valid
installed artifact the response has `state=model_unavailable`. Requests enabling
an absent/incompatible model return HTTP 503 with a structured code/message. A
tensor/runtime failure after worker start becomes an explicit job/camera failure.

For a file job, POST the existing `video` multipart upload plus `settings` JSON:

```json
{
  "classes": ["person", "backpack", "laptop", "suitcase"],
  "features": {"enabled": true},
  "anticipation": {
    "enabled": true,
    "model_id": "action-gru-v1",
    "device": "cpu",
    "horizons_s": [1.0]
  }
}
```

After `done`, `GET /api/jobs/{id}/forecasts` returns NDJSON: a schema header, sampled
`forecast_frame` records, then `{record_type:end, complete:true}`. Disabled/missing
output is 404; unfinished/failed jobs are 409. Cancellation/failure leaves no
complete end record. The job's logical ID is the source namespace, rather than a
private server pathname. Existing track/report and feature-cache endpoints remain.

CLI equivalent:

```bash
python -m src.vision.pipeline recording.mp4 --out out/job-001 \
  --classes person backpack laptop suitcase \
  --anticipation-model action-gru-v1 --anticipation-device cpu --horizons 1
```

For a camera, put the same settings in the existing `POST /api/cameras` request
with a configured `source_id`. Camera request `device` selects vision processing;
`settings.anticipation.device` separately selects the small GRU. Keeping GRU on CPU
while YOLO uses MPS is supported. The worker adds `forecasts` and `anticipation`
to the same JPEG/frame message. Unsampled frames contain no carried-over forecast:
`forecasts=[]`, `anticipation.state=not_sampled`.

## Forecast contract and handoff to Asylkhan

The implemented wire format is validated by
[runtime-forecast.schema.json](../schemas/action-anticipation/runtime-forecast.schema.json).
It covers an individual candidate/horizon forecast and a sampled `forecast_frame`.
The NDJSON schema/end records and live unsampled/disabled status envelopes are
separate transport records. The older request-oriented proposal
[forecast.schema.json](../schemas/action-anticipation/forecast.schema.json) is
retained for its existing examples; it does not describe runtime output.

| Initial proposal | Implemented runtime |
|---|---|
| `source_video_id`, `observation_time` | `source_id`, `observation_time_s` |
| String `object_track_id`, `participant_track_ids` | Current integer `object_id`, `person_ids`; no future role IDs |
| Numeric media-time `issued_at` | UTC date-time string `issued_at`; media time stays in `observation_time_s` |
| Single quality enum | `data_quality` array plus an explicit outcome `state` |
| Event-only action | `pickup`, `handover`, `none`, or null when unready/expired |

Do not copy numeric media time into the UTC field or treat a proposed request ID
as a current tracker ID. The viewer must consume the runtime schema and states.

A frame record contains `source_id`, `frame_id`, `timestamp_s`, model version/device,
quality and timing plus a bounded `forecasts` array. One candidate/horizon record has:

| Fields | Meaning |
|---|---|
| `forecast_id` | Source/frame/candidate/horizon/version/hash identity; deterministic for that computation |
| `source_id`, `frame_id`, `object_id`, `person_ids`, `object_class` | Current observation/candidate identity; person slots are not future roles |
| `observation_time_s`, `timestamp_source` | Original media/capture monotonic time of the latest available observation |
| `issued_at` | Actual UTC issue time after inference, not a future contact/completion timestamp |
| `horizon_s`, `horizon_end_time_s` | Future interval length/upper edge in source time, not an exact contact-time estimate |
| `state`, `action`, `score`, `threshold` | Quality-gated model outcome and its validation threshold |
| `model_version`, `weights_sha256`, `schema_version`, `device` | Reproduction/traceability |
| `score_kind` | `softmax_score_not_verified_probability`; do not show as a calibrated percentage |
| `artifact_purpose` | `trained` in production; diagnostics remain explicitly `test_fixture` |
| `data_quality`, `latency_ms`, `remaining_horizon_s` | Readiness, measured processing delay and live horizon budget |

States are distinct:

- `forecast`: highest class is pickup/handover and meets that head's threshold.
- `below_threshold`: highest class is an event but its score is below threshold.
- `no_event`: the model's highest class is `none`; it is not proof of absence.
- `insufficient_data`: warmup, missing object/participant/pose, low visibility,
  sparse/changed identity history or another extractor quality failure. Score and
  action are null; GRU is not run for unready windows. Handover also needs two people.
- `expired`: the live read-return-to-issue delay already consumed the horizon.
  It must not be displayed or stored as a fresh anticipated alert.

Frame-level `no_candidates`, `not_sampled`, `disabled` and failed model availability
are not no-event decisions. Old predictions must not be attached to a different
frame/connection, backdated to contact time or shown as a completed action. Reuse
the DIP-56 JPEG/ACK/scaling rules. Alert persistence/deduplication and the forecast
viewer remain their own tasks; raw scores alone are not confirmed incidents.

## Timing and verification

`forward_ms` synchronizes the selected device and includes GRU, softmax and output
transfer. `inference_ms` also includes array encoding/device input transfer/lock
wait. `total_processing_ms` starts before detector/pose processing. For cameras,
`capture_to_issue_ms` uses read-return monotonic time and `remaining_horizon_s` is
computed at issue. For files those two live-clock fields are null; source time and
wall-clock processing time remain separate. JPEG/WS/render delay occurs afterward,
and sensor/driver buffering is outside these measures. The viewer must further
expire forecasts; the remaining budget does not subtract unknown network transit.

```bash
python -m src.vision.benchmark_gru --model-id action-gru-v1 --device cpu \
  --iterations 50 --out out/gru-cpu.json
```

This benchmark uses synthetic ready windows to measure computation, not action
quality or full-camera latency. Its standalone `--allow-test-fixture` option is
for explicit diagnostics only; there is no equivalent public request option.

Results and limits: [DIP-58 verification](../evidence/dip-58-verification.md).
Primary interfaces:
[PyTorch GRU](https://docs.pytorch.org/docs/2.15/generated/torch.nn.GRU.html),
[restricted checkpoint loading](https://docs.pytorch.org/docs/2.15/notes/serialization.html),
[MPS device](https://docs.pytorch.org/docs/2.15/notes/mps.html).

## Defense explanation

"I connected one versioned GRU runtime to both file and camera processing. It uses
the same past-only feature windows, normalization and missing-data masks, validates
the artifact and publishes forecasts with their original frame/time and model
identity. Unready or late inputs cannot become fresh predictions. Tests and
CPU/MPS timing verify the integration; the actual trained model and independent
action-quality evaluation must be supplied by the training/evaluation tasks."
