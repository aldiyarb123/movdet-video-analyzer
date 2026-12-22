# DIP-69: manage and roll back compatible model artifacts through the API

Issue: [DIP-69](https://movdet-video-analyzer.youtrack.cloud/issue/DIP-69). Owner: Alikhan.
Parent: DIP-66. Related: [DIP-58](dip-58.md) (GRU inference, artifact contract).
Required for: DIP-72 (one-command Docker release).

## Behavior

```text
POST /api/anticipation/models (model_id, manifest.json, weights.pt)
  -> <models_root>/.upload-XXXX/<model_id>/        hidden staging directory, same volume
  -> validate_artifact (contract checks + DIP-58 read_artifact)
  -> os.rename -> <models_root>/<model_id>/         installed, NOT active
POST /api/anticipation/models/<model_id>/activate
  -> validate_artifact again -> registry.json: active = model_id, history += entry
POST /api/anticipation/models/rollback
  -> previous distinct model in history -> validate again -> active = previous, history += entry
POST /api/jobs, POST /api/cameras with anticipation.model_id = null
  -> resolved once to the active model; job/session records model_id, model_version, weights_sha256
```

Code: `src/backend/model_registry.py` (state, validation, install), `src/backend/model_api.py`
(router, tag `anticipation`). Installed artifacts are never modified or deleted by the API.

### Registry state

`<models_root>/registry.json` (`MOVDET_ANTICIPATION_MODELS`, default `models/anticipation`):

```json
{
  "active": "model-b",
  "history": [
    {"model_id": "model-a", "model_version": "a-1", "weights_sha256": "…", "activated_at": "2026-12-22T10:00:00+00:00", "action": "activate"},
    {"model_id": "model-b", "model_version": "b-1", "weights_sha256": "…", "activated_at": "2026-12-22T10:05:00+00:00", "action": "activate"}
  ]
}
```

- Writes go to a temporary file in the same directory, are flushed with `fsync` and moved
  with `os.replace`. A crash during a write leaves the previous file intact.
- Writes and installs are serialized by a process lock plus an advisory `flock` on
  `<models_root>/.registry.lock`, so concurrent requests or workers cannot interleave.
- Without `registry.json` no model is active. Jobs then use `action-gru-v1`, which matches
  the pre-DIP-69 default.
- An unreadable `registry.json` is reported as `503 registry_unavailable`. The API never guesses
  a model in that case.
- History keeps the latest 200 entries.

### Compatibility validation

One function (`validate_artifact`) is used for upload, activation and rollback:

| Check | Error code |
|---|---|
| `schema_version == interaction-v1` and `feature_names == FEATURE_NAMES` (all 149, same order) | `incompatible_feature_contract` |
| `labels == ["none", "pickup", "handover"]` in this exact order | `incompatible_class_order` |
| `horizons_s` is a subset of 0.5, 1 and 2 s | `incompatible_horizons` |
| DIP-58 manifest schema: extractor, normalization, architecture, temperatures, thresholds | `invalid_manifest` |
| `purpose == "trained"`; test fixtures are refused | `untrained_artifact` |
| `weights.pt` present, ≤ 64 MiB, SHA-256 equals `weights_sha256` | `weights_missing`, `invalid_weights`, `weights_hash_mismatch` |
| Model ID is a plain directory name (`MODEL_ID`) | `invalid_model_id` |
| Upload only: the model ID is not installed yet | `model_exists` |
| Rollback only: the artifact still has the SHA-256 recorded in history | `artifact_changed` |

The class order is enforced because the GRU output head follows the manifest labels. The DIP-58
schema allows any permutation, so a permuted model would load and produce wrong actions.

## Endpoints

| Method and path | Success | Errors |
|---|---|---|
| `GET /api/anticipation/models` | 200; each entry has `active: true/false`, plus `active_model_id` | none |
| `POST /api/anticipation/models` (multipart: `model_id`, `manifest`, `weights`) | 201; model metadata, `active: false` | 409 `model_exists`; 413 `artifact_too_large` (manifest > 256 KiB, weights > 64 MiB); 422 validation codes above |
| `POST /api/anticipation/models/{model_id}/activate` | 200; history entry, `active` | 404 `model_not_found`; 422 validation codes; 503 `registry_unavailable` |
| `GET /api/anticipation/models/active` | 200; `active`, `model_version`, `weights_sha256`, `activated_at`, `state: available`, or `{"active": null, "state": "model_unavailable"}` | 503 `registry_unavailable` |
| `POST /api/anticipation/models/rollback` | 200; history entry with `action: rollback` | 409 `no_previous_model`; 404/422 if the previous artifact is gone or invalid; 503 |
| `GET /api/anticipation/models/history` | 200; `history` list | 503 |

Error bodies follow the existing DIP-58 style: `{"detail": {"code": "...", "message": "..."}}`.
Responses never contain file system paths. If an active artifact is changed by hand after
activation, `GET .../active` reports `state: unavailable` with its `error_code`.

### Using the active model

`AnticipationSettings.model_id` is now optional. With `null` or omitted, `POST /api/jobs` and
`POST /api/cameras` resolve the active model **once**, before the DIP-58 preflight:

- the resolved ID is written into the stored job/camera settings;
- `Job.anticipation_model` / `CameraStatus.anticipation_model` record `model_id`, `model_version`
  and `weights_sha256`; forecasts already carry `model_version` and `weights_sha256`;
- the pipeline result `tracks.json -> anticipation` holds `model_id`, `model_version` and
  `weights_sha256` of the resolved artifact.

A running job or camera session keeps its model when another model is activated or rolled back
(installed artifacts are immutable). An explicit `model_id` keeps working as before.

## Acceptance criteria

| # | Criterion | Implementation | Tests (`tests/test_model_registry.py`) |
|---|---|---|---|
| 1 | Upload, compatibility validation, activation, active-version lookup and rollback | `model_api.py` endpoints over `model_registry.py` | `test_compatible_artifact_upload_is_not_active_until_activated`, `test_rollback_demo_returns_to_previous_version` |
| 2 | Compatible artifact accepted | Full check, staged install, 201, not active until activation | `test_compatible_artifact_upload_is_not_active_until_activated` |
| 3 | Incompatible feature contract or class order rejected | `check_contract` codes `incompatible_feature_contract` / `incompatible_class_order`; existing `read_artifact` checks | `test_incompatible_feature_contract_is_rejected_and_active_model_kept` (changed order, missing feature), `test_wrong_schema_version_is_an_incompatible_feature_contract`, `test_incompatible_class_order_is_rejected_and_active_model_kept`, `test_unsupported_horizon_is_rejected`, `test_existing_read_artifact_checks_are_applied`, `test_weights_not_matching_manifest_sha256_install_nothing`, `test_oversized_weights_are_rejected_before_install` |
| 4 | Rejection preserves the active model | Validation happens before any state change; staging directory removed; atomic registry write | the tests above plus `test_activation_of_artifact_that_became_invalid_keeps_active_model`, `test_rollback_target_that_became_invalid_keeps_active_model`, `test_artifact_replaced_by_hand_is_not_a_valid_rollback_target`, `test_failed_registry_write_leaves_previous_file_intact`, `test_concurrent_activations_keep_a_valid_registry`, `test_duplicate_model_id_is_409_and_keeps_the_original` |
| 5 | Demonstrate rollback to the previous version | `rollback` re-activates the previous distinct model; 409 without one | `test_rollback_demo_returns_to_previous_version` |
| 6 | Jobs/cameras use the active model; running work unaffected | `resolve_settings` at job/camera start; recorded `anticipation_model` and `tracks.json -> anticipation` | `test_job_without_model_id_records_active_model_and_ignores_later_activation`, `test_camera_session_without_model_id_records_active_model`, `test_missing_registry_keeps_the_previous_default`, `test_tracks_json_records_resolved_model_id_version_and_sha` (`tests/test_anticipation_runtime.py`, needs PyTorch) |

### Additions beyond the issue text

| Addition | Why | Test (`tests/test_model_registry.py`) |
|---|---|---|
| `GET /api/anticipation/models/history` | Shows the activation/rollback trail used by the demo and for audit | `test_history_endpoint_lists_activations_in_order_without_paths`, `test_rollback_demo_returns_to_previous_version` |
| `incompatible_horizons` error code | A horizon outside 0.5/1/2 s gets its own code instead of the generic `invalid_manifest` | `test_unsupported_horizon_is_rejected` |
| `artifact_changed` on rollback | A model directory replaced by hand after activation is not silently treated as the old version | `test_artifact_replaced_by_hand_is_not_a_valid_rollback_target` |

## Demo

Start the API (`uvicorn src.backend.app:app`) with `MOVDET_ANTICIPATION_MODELS` pointing to the
model directory. `a/`, `b/` and `c/` each hold a `manifest.json` and a `weights.pt`, e.g. two
DIP-57 runs (`out/aa_gru/<run_id>/artifact`). `c/manifest.json` has its labels reordered to
`["none", "handover", "pickup"]`.

```bash
API=http://127.0.0.1:8000/api/anticipation/models

# 1. upload A (installed, not active) and activate it
curl -s -X POST $API -F model_id=action-gru-a -F manifest=@a/manifest.json -F weights=@a/weights.pt
curl -s -X POST $API/action-gru-a/activate
curl -s $API/active                         # "active": "action-gru-a"

# 2. upload B and activate it
curl -s -X POST $API -F model_id=action-gru-b -F manifest=@b/manifest.json -F weights=@b/weights.pt
curl -s -X POST $API/action-gru-b/activate
curl -s $API/active                         # "active": "action-gru-b"

# 3. upload incompatible C: rejected, nothing installed, B stays active
curl -s -w '\n%{http_code}\n' -X POST $API -F model_id=action-gru-c \
     -F manifest=@c/manifest.json -F weights=@c/weights.pt
                                            # 422 {"detail":{"code":"incompatible_class_order",...}}
curl -s $API | python -m json.tool          # A and B listed, B "active": true, no C
curl -s $API/active                         # still "action-gru-b"

# 4. roll back to A
curl -s -X POST $API/rollback               # {"model_id":"action-gru-a","action":"rollback",...}
curl -s $API/active                         # "active": "action-gru-a"
curl -s $API/history                        # activate A, activate B, rollback A
curl -s -X POST $API/rollback               # back to B: rollback toggles to the previous distinct model
```

The same flow runs without real weights in `test_rollback_demo_returns_to_previous_version`.

## Limitations

- There is no authentication: anyone who can reach the API can upload or activate models. Expose
  it only on a trusted network until the release (DIP-72) adds access control or a reverse proxy.
- Validation checks the contract and integrity, not quality. A compatible artifact with poor
  weights is accepted; quality evidence comes from DIP-57/DIP-63. Weights are loaded (and
  `incompatible_weights` detected) when a job or camera session starts, not at upload.
- Rollback goes to the most recent *other* model in history, so repeated rollbacks toggle
  between two versions. Activate an older model explicitly to go further back.
- There is no delete endpoint; remove an unused artifact by hand while it is not active.
- The file lock is advisory and POSIX-only (Linux/macOS, the Docker image); several API
  replicas need a shared models volume that supports `flock`.

## Follow-up

- Frontend types should allow model_id to be omitted (Asylkhan, UI). The UI currently always sends
  an explicit `model_id`, so it keeps working, but it cannot select "use the active model" yet.
