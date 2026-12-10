# API contract

`openapi.json` is generated from the FastAPI code and is the contract between the backend (DIP-14) and the frontend (DIP-17).

```bash
uvicorn src.backend.app:app --reload           # API on http://127.0.0.1:8000, docs at /docs
python -m src.backend.export_openapi docs/api/openapi.json   # regenerate after API changes
```

| Endpoint | Purpose | Requirement |
|---|---|---|
| `GET /api/health` | Service check | — |
| `POST /api/jobs` | Upload `video` + `settings` (JSON), returns the job (201) | FR-01, FR-02, NFR-08 |
| `GET /api/jobs` | History, newest first | FR-12 |
| `GET /api/jobs/{id}` | Status and progress 0..1 | FR-03 |
| `GET /api/jobs/{id}/events` | Server-Sent Events until the job ends | FR-03 |
| `POST /api/jobs/{id}/cancel` | Cancel | FR-03 |
| `DELETE /api/jobs/{id}` | Delete job and files | FR-12 |
| `GET /api/jobs/{id}/video` | Uploaded video for the viewer | FR-09 |
| `GET /api/jobs/{id}/tracks` | Tracks, boxes as `[frame, x, y, w, h]`; `?moving_only=true` | FR-09 |
| `GET /api/jobs/{id}/features` | Complete pose/interaction NDJSON cache for jobs created with features enabled | DIP-52 |
| `GET /api/jobs/{id}/report.json` · `report.csv` | Export in `docs/schemas/export-report.schema.json` | FR-11 |
| `GET /api/jobs/{id}/tracks/{tid}/crop?index=0` · `clip` | Artefacts of a moving track | FR-07, FR-08 |
| `GET /api/cameras/sources` | Configured source IDs/kinds/labels; private RTSP URLs are omitted | DIP-56 |
| `POST /api/cameras` | Start the single webcam/RTSP worker (201); unknown source 404, active camera 409 | DIP-56 |
| `GET /api/cameras` · `GET /api/cameras/{id}` | Recent sessions and live status/metrics | DIP-56 |
| `POST /api/cameras/{id}/stop` | Idempotent stop and cleanup | DIP-56 |
| `WS /api/cameras/{id}/stream` | Atomic JPEG + observations, status heartbeats and frame acknowledgements | DIP-56 |
| `GET /api/anticipation/models` | Installed GRU IDs and manifest/checksum availability; no weights loaded eagerly | DIP-58 |
| `GET /api/jobs/{id}/forecasts` | Complete causal forecast NDJSON for an anticipation-enabled finished job | DIP-58 |
| `GET /api/alerts` · `GET /api/alerts/{id}` | Persistent, filtered alert history and immutable first forecasts | DIP-60 |
| `GET /api/alerts/export.json` · `export.csv` | Bounded page exports, including pagination cursor | DIP-60 |
| `PATCH /api/alerts/{id}/confirmation` | Versioned manual confirmation, separate from the prediction | DIP-60 |
| `GET /api/alerts/{id}/clip` | H.264 evidence, Range support and explicit missing/partial/pending states | DIP-60 |

Errors return `{"detail": "<readable message>"}`: 400 empty file, 413 too large, 415 wrong type, 422 invalid settings or unreadable video, 404 unknown job, 409 results not ready.

`MOVDET_PROCESSOR=stub` (default) fakes the analysis so the UI can be built without models; `pipeline` runs `src/vision/pipeline.py` (DIP-16).

For DIP-52, use the `pipeline` processor and upload settings with
`"classes":["person","backpack"],"features":{"enabled":true}`. The default
is features disabled. Enabled extraction requires YOLO, `person`, and at least
one selected laptop/backpack/suitcase target. After `done`, `/features` returns
`application/x-ndjson`: schema metadata, sampled frames, and a complete end record.
Missing/disabled caches return 404; results from jobs that are not `done` return
409. Stub/MOG2 feature requests return 422. The settings and output contract are
described in [DIP-52](../action-anticipation/dip-52.md).

Camera processing always uses YOLO and is independent of `MOVDET_PROCESSOR` and
the finite file-job queue. Install the ML dependencies for live processing. The
source registry, frame/ACK contract, freshness rules, viewer scaling and latency
probe are described in [DIP-56](../action-anticipation/dip-56.md). WebSockets are
documented there because OpenAPI describes HTTP routes only.

Anticipation is opt-in and requires features plus an installed, compatible trained
GRU artifact. Missing/unavailable artifacts/devices return 503 with a structured
`detail.code`/`detail.message`; shape/runtime failures after starting become an
explicit worker/job failure. A missing model never becomes a no-event prediction.
File forecasts use `/forecasts`; camera frames include same-frame `forecasts` and
`anticipation` metadata. See [DIP-58](../action-anticipation/dip-58.md) for settings,
artifact/export instructions, states, timestamps, score semantics and timings.

Persistent alerts and recording are separately opt-in: add `"alerts":{"enabled":true}`
to a file/camera request with anticipation enabled. History survives restarts and
job deletion. See [DIP-60](../action-anticipation/dip-60.md) for grouping, filters,
review concurrency, page exports, clip limits and frontend integration. Storage
failures return HTTP 503 with `detail.code=alert_storage_unavailable`.
