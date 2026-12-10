# DIP-60: persistent alerts, history and evidence clips

Issue: [DIP-60](https://movdet-video-analyzer.youtrack.cloud/issue/DIP-60).
Owner: Aldiyar. Branch: `DIP-60-alerts-history`.

The shared file/camera GRU output now feeds one versioned selection/grouping rule
and a SQLite history. Evidence recording consumes already observed frames after
inference; buffered/future frames never become model inputs. The first forecast,
including its original `issued_at`, remains immutable. A separate manual review
can confirm, reject or mark the subsequent event uncertain. Elapsed horizon time
does not automatically confirm an event.

## Enable explicitly

Install both requirement files for real analysis. `imageio-ffmpeg` supplies the
encoder; its [official documentation](https://github.com/imageio/imageio-ffmpeg)
describes binary discovery and the `IMAGEIO_FFMPEG_EXE` server-side override.
The current local API does not require an external API/Bearer token.

Upload the existing `video` multipart file with settings such as:

```json
{
  "classes": ["person", "backpack"],
  "features": {"enabled": true},
  "anticipation": {"enabled": true, "model_id": "action-gru-v1", "horizons_s": [1.0]},
  "alerts": {
    "enabled": true,
    "actions": ["pickup", "handover"],
    "object_classes": ["backpack"],
    "min_score": 0.0,
    "grouping_window_s": 1.0,
    "save_clips": true,
    "pre_roll_s": 3.0,
    "post_roll_s": 3.0,
    "max_clip_s": 20.0
  }
}
```

The same `settings` object works inside `POST /api/cameras` with a configured
`source_id`. Alerts default to **disabled**; ordinary analysis/preview does not
start this recorder. `save_clips=false` keeps history without recording video.
Enabling alerts requires anticipation, which in turn requires matching features
and an installed production artifact. Missing weights still return 503; there is
no public test-fixture bypass or endpoint accepting client-invented forecasts.

CLI equivalent:

```bash
MOVDET_PROCESSOR=pipeline uvicorn src.backend.app:app --host 127.0.0.1 --port 8000
python -m src.vision.pipeline recording.mp4 --out out/job-001 \
  --classes person backpack --anticipation-model action-gru-v1 \
  --save-alerts --alerts-root data/alerts
```

## Selection and grouping

Only ready `state=forecast` records with empty quality flags and the selected
action/object pass. The score must reach both the model's own threshold and
`alerts.min_score`. Production ignores `test_fixture` artifacts, missing/low-score
outcomes, no-event, insufficient-data and expired records. A live observation that
has already consumed its horizon is not selected by the recorder.

Default grouping follows the agreed inclusive 1.0 s observation-time gap. The key
contains source kind, run ID, connection/source namespace, object, sorted current
participants, action, horizon, model version, weights hash, feature schema,
artifact purpose, model threshold and the selection-policy fingerprint. Another
connection, horizon, model or threshold starts a separate group. Person IDs are
current tracker identities, not retrospectively inferred giver/receiver roles.
The default primary horizon is 1 s; selecting several heads creates per-horizon
groups rather than silently changing the first forecast's horizon.

Repeated frames and out-of-order replays are ignored, including after restart.
Valid later repeats update `last_forecast`, count and peak score. They never
replace `forecast`, its score, observation/issue time or original model metadata.
SQLite `BEGIN IMMEDIATE` transactions make this decision atomic across workers.
`policy_version=alert-group-v1:<hash>` identifies the saved selection settings.

## History contract for Asylkhan

| Endpoint | Result |
|---|---|
| `GET /api/alerts` | `{schema_version:"alerts-v1", alerts:[...], next_cursor}` |
| `GET /api/alerts/{id}` | One resource, or 404 |
| `GET /api/alerts/export.json` | Same page envelope; default limit 100 |
| `GET /api/alerts/export.csv` | One page; `X-Next-Cursor` header, empty when finished |
| `PATCH /api/alerts/{id}/confirmation` | Review update, or 409 on stale review revision |
| `GET /api/alerts/{id}/clip` | MP4/Range response or an explicit state/error |

Filters shared by history and exports: `source_kind=file|camera`, `run_id`
(job/camera session ID), `source_id` (including camera connection), `action`,
`object_class`, `model_version`, `min_score`, `confirmation`, `clip_state`, `since`
and `until`. Time bounds must include a timezone and refer to the **first UTC
issue time**, not media seconds. Score filters use the immutable first score;
the separate `peak_score` is display context. Invalid bounds/cursors return 422.

`limit` is 1–100 (history defaults to 50). Follow `next_cursor` with the same
filters. Ordering is first issue time descending, then ID. The cursor freezes
the insertion boundary so new alerts do not duplicate/shift subsequent pages.
Reviews and clip states can still change; this is not a historical snapshot of
all mutable fields. Each export is intentionally bounded; paginate to export a
larger history. CSV includes the complete first forecast as `forecast_json` and
escapes spreadsheet-formula prefixes in text fields.

Each alert resource contains:

| Field | Meaning |
|---|---|
| `id`, `source_kind`, `run_id`, `source_id` | Alert identity and source/run namespace |
| `forecast` | Complete immutable first [runtime forecast](../schemas/action-anticipation/runtime-forecast.schema.json), including IDs, action, horizon, score, thresholds, original times, quality, latency and model identity |
| `last_forecast`, `forecast_count`, `peak_score` | Subsequent grouped observations; separate from the first issue |
| `policy`, `policy_version` | Selection/recording settings and versioned rule fingerprint |
| `confirmation`, `review_history` | Manual status, review revision, reviewer label, note and audit trail |
| `clip` | Availability, URL, requested/actual source-time coverage, truncation, gaps and codec |
| `created_at`, `updated_at` | Storage timestamps; never substituted for forecast issue time |

The machine-readable resource schema is [alert.schema.json](../schemas/action-anticipation/alert.schema.json);
the HTTP contract is [openapi.json](../api/openapi.json). A softmax score is not a
verified probability or proof that an incident occurred.

Review request, using the current `confirmation.revision`:

```json
{"status":"confirmed","expected_revision":0,"reviewer":"team-reviewer","note":"Reviewed the complete clip."}
```

Statuses: `unreviewed`, `confirmed`, `rejected`, `uncertain`. The reviewer is a
user-entered label, not authenticated identity. A stale revision returns
`confirmation_revision_conflict`; refresh before retrying. Forecast repeats do
not change the review revision or erase manual decisions.

## Evidence timing and limits

File callbacks receive the same original frame immediately after its GRU result,
before the next frame is read. Camera recording runs in the isolated worker,
before the latest-frame IPC queue; it does not depend on an open WebSocket or
client ACK. Packet `alert_ids`, when enabled, are **history references**, not fresh
alert notifications. Preserve the original forecast expiry/timing rules in the UI.
Camera latency metrics include persistence overhead; a stale delivery is dropped.

The ring samples at up to 10 Hz (forecast frames are retained), with a maximum of
310 frames / 8 MiB compressed JPEG payload. There are at most four collecting
clips and four running/queued encodings (one encoder thread). The conservative
compressed-payload bound is 72 MiB per recorder, plus decoder/encoder working
memory. Recording uses preview frames, so it is not a full-rate CCTV archive.
Capacity exhaustion preserves the alert and marks its clip failed explicitly.

Repeats extend post-roll only while collecting, up to `max_clip_s` (maximum 30 s).
Once encoding starts, repeats cannot silently extend that clip's promised range.
H.264/yuv420p MP4 files are published by atomic rename after successful encoding;
each FFmpeg invocation has a 30 s timeout. Source-time samples are resampled by
holding the latest observed frame, without future interpolation. Coverage is
reported to one 10 Hz sample interval; timestamp gaps over 0.5 s are listed in
`clip.gaps_s`. These view-only frames never affect a prediction.

`clip.start_s`/`end_s` are observed source times; the playable last frame occupies
one additional output frame interval. `sample_timestamps_s`, FPS and dimensions
support UI mapping. A short source, restart/reconnect, resolution change or an
insufficient pre-buffer yields explicit partial coverage instead of fabricated
pre/post-roll. Different connections/resolutions never share a ring.

| Clip state | GET `/clip` behavior |
|---|---|
| `pending`, `encoding` | 202 `clip_pending`, retry after 1 s |
| `ready`, `partial` | 200 or 206, `video/mp4`; `X-Clip-Completeness` distinguishes them |
| `disabled`, `failed`, `interrupted` | 409 with the state/code |
| `missing` or a removed ready file | 404; history is retained and updated to missing |

## Storage and readiness

History lives in `<MOVDET_DATA_DIR>/alerts/history.sqlite3` (WAL); independent
clips live in `alerts/clips/<alert-id>.mp4`. Deleting a finite job does not erase
its alert/evidence. Use one backend process per data directory, as required by
the existing in-process job/camera managers. Startup marks unfinished recordings
interrupted; forced camera termination also marks its pending evidence interrupted.
Storage failures return structured `alert_storage_unavailable`, without private
paths. Encoder failure leaves an explicit failed clip and the original alert.

The frontend remains responsible for its forecast/history screens and their
opt-in recording controls. Real-data GRU weights and independent action-quality
evaluation remain separate dependencies; this task does not supply a trained
model or measured prediction accuracy. Tests deliberately use marked diagnostic
fixtures and a private test-only injection, while production still rejects them.

Run `python -m pytest -q tests/test_alerts.py`. It checks transaction/replay rules,
restart, filters/cursors, manual review, storage and encoder errors, bounded clip
capacity, real H.264 decoding, camera persistence without a viewer, and an actual
PyTorch file-job -> history -> clip HTTP workflow. See the attached PR/evidence
for full-suite results and the public-video smoke check.
