# DIP-62: forecast log, evidence review and UX check

Issue: [DIP-62](https://movdet-video-analyzer.youtrack.cloud/issue/DIP-62).
Owner: Asylkhan. Branch: `DIP-62-forecast-log`, based on `main` after DIP-61 (PR #38).

DIP-62 completes the frontend path **source/object → alert → log → video before/after →
review → export** on top of the DIP-60 history API ([dip-60.md](dip-60.md)). It adds no
backend code. This page describes the behaviour that is actually implemented; it is
also the user instruction for the log.

## Prerequisites and honest limits

- Alerts exist only when a file job or camera session runs with **Forecast mode →
  forecasting and "Save alerts and evidence clips" enabled** (DIP-55/DIP-61 settings).
  Enabling them requires an installed, compatible trained GRU artifact.
- **No trained GRU weights are installed yet.** Requests that enable forecasting or
  alerts return HTTP 503 (`model_not_found`; `GET /api/anticipation/models` reports
  `model_unavailable`). Therefore no real alert or evidence clip has been shown in this
  UI yet. The log logic is covered by unit tests with fixtures that validate against
  `alert.schema.json`; live alerts and clips will be checked after the weights are
  installed.
- A score is a softmax output (`softmax_score_not_verified_probability`). It is never
  shown as a percentage or probability, and an alert is not proof that an action happened.

## Routes

| Route | Screen |
|---|---|
| `#/alerts?<filters>` | Alert log. Header link "Alert log" on every screen |
| `#/alerts/<id>?<filters>` | One alert: clip, first forecast, context, policy, review. "Back" keeps the filters |
| `#/jobs/<id>?t=<seconds>` | DIP-48 results viewer opened at a source time (from a file alert) |

The log filters live in the URL query, so a page reload, the browser back button or a
shared link reproduce the same filtered view.

## Log (`GET /api/alerts`)

- Filters (all from the DIP-60 contract): `source_kind`, `run_id`, `source_id`, `action`,
  `object_class`, `model_version`, `min_score`, `confirmation`, `clip_state`, `since`,
  `until`. Filters are edited in a form and applied together.
- `since`/`until` filter the **first UTC issue time**. They are entered in the browser's
  timezone (shown as e.g. `UTC+05:00`) and sent as ISO 8601 with that explicit offset.
  `since > until`, a missing timezone and a minimum score outside 0–1 are rejected in
  the browser; any other invalid bound or cursor is shown with the backend's 422 text.
- Pagination: 50 per page, "Load more" follows `next_cursor` with unchanged filters.
  Changing filters starts a new list.
- Each row shows the **first forecast**: issue time (local and UTC), observation time and
  frame, "Pickup/Handover expected in N s", object and person track IDs,
  `score … (threshold …)`, source kind, run ID and model version, review status and clip
  state. `peak_score` and the number of grouped forecasts are labelled "context".
- Empty states: "No alerts yet …" (no filters) and "No alerts match these filters".
  Errors: backend unavailable (with Retry), `alert_storage_unavailable` (503), 422.

## Alert detail (`GET /api/alerts/{id}`)

- **First forecast (immutable):** action and horizon, object, people, `issued_at` (local
  and UTC), `observation_time_s` and frame, window end, score and threshold, score kind,
  data-quality flags (decoded), model version, artifact purpose, feature schema, weights
  hash prefix, device and latency. "Refresh" re-reads the alert; these values come only
  from `forecast` and therefore cannot change.
- **Later observations (context):** `forecast_count`, `peak_score`, last observation.
- **Source and policy:** source kind, run, source ID, `policy_version` and the saved
  `AlertSettings`; `created_at`/`updated_at` are labelled storage times, not issue time.
- File alerts link to the source job at the forecast moment (`#/jobs/<run>?t=…`). If the
  job was deleted, the viewer reports "Job not found"; the alert and its clip remain.

## Evidence clip (`GET /api/alerts/{id}/clip`)

The clip state is probed with a one-byte range request before the player is shown:

| Response | UI |
|---|---|
| 202 `clip_pending` (`pending`/`encoding`) | "Collecting post-roll…" / "Encoding the clip…", re-checked every second (Retry-After); "Stop waiting" stops polling; polling also stops when leaving the screen. When it settles, the alert is re-read for final clip metadata |
| 200/206 `ready`/`partial` (`X-Clip-Completeness`) | Player |
| 409 `clip_disabled`/`clip_failed`/`clip_interrupted` | Explanation with the code |
| 404 `clip_missing` | "The clip file is missing on the server; the alert itself is kept." |
| 404 without a clip code | The alert does not exist |

The player opens **on the forecast moment**. Output frame *k* shows the latest observed
sample at or before `start_s + k / fps` (see `src/vision/alert_evidence.py`); the
moment is the first output frame showing the latest sample at or before
`forecast.observation_time_s` (from `sample_timestamps_s`, or `observation_time_s −
start_s` when no samples are listed). A timeline under the video shows the covered
"before" part, an orange marker at the forecast moment, the playback cursor and hatched
gaps (`gaps_s`, > 0.5 s without frames). The legend gives the seconds of evidence
before/after the moment, incomplete pre/post-roll, requested vs actual coverage, FPS
and size. "Go to forecast moment" returns to the marker. Seeking only changes the
playback position.

## Review (`PATCH /api/alerts/{id}/confirmation`)

Status (`unreviewed`/`confirmed`/`rejected`/`uncertain`), a reviewer label (remembered in
this browser; not an authenticated identity) and a note are sent with
`expected_revision` = the revision the reviewer saw. On 409
`confirmation_revision_conflict` the UI re-reads the alert, keeps the draft and says
"The review was changed elsewhere (now revision N, status …). Your draft is kept; check
it and save again." The review history is listed. A review never changes the forecast.

## Export (`GET /api/alerts/export.json` / `export.csv`)

Both formats use the current filters. "This page" downloads one page (up to 100 alerts);
"All pages" follows the cursor (`next_cursor` / `X-Next-Cursor`) with the same filters,
shows "Exported page N · M alert(s)…", can be cancelled and stops at 100 pages with a
message to narrow the filters. JSON pages are merged into one `alerts-v1` envelope
(`next_cursor: null`); CSV pages keep one header row. CSV contains the complete first
forecast in `forecast_json` and the backend's formula escaping.

## Code

| Path | Purpose |
|---|---|
| `frontend/src/api/aa/alerts.ts` | DIP-60 client: list/get, review, clip probe, page exports, error texts |
| `frontend/src/components/alerts/alertFilters.ts` | Filters ↔ URL, timezone conversion, client checks |
| `frontend/src/components/alerts/clipTiming.ts` | Forecast moment and source time inside a clip |
| `frontend/src/components/alerts/AlertLog.tsx`, `AlertDetail.tsx` | Log and detail screens |
| `frontend/src/components/alerts/ClipPlayer.tsx`, `ReviewPanel.tsx`, `ExportPanel.tsx` | Clip states/player, review, export |

## Reproduce

```bash
# Backend with DIP-60 (from main), one process per data directory:
MOVDET_PROCESSOR=pipeline uvicorn src.backend.app:app --host 127.0.0.1 --port 8000
cd frontend && npm install && npm run dev        # http://localhost:5173/#/alerts
npm run build && npm run lint && npm test
python -m pytest -q                               # from the repository root
```

Without weights the log is empty and alert-enabled requests return 503; this is the
expected behaviour. The usability procedure is in [usability-test.md](usability-test.md)
and the defense walkthrough in [defense-scenario.md](defense-scenario.md). Results:
[DIP-62 verification](../evidence/dip-62-verification.md).
