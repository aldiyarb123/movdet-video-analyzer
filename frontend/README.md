# MotionScope frontend

React + TypeScript + Vite. The dev server proxies `/api` to the backend on
`http://127.0.0.1:8000` (`vite.config.ts`); in Docker, nginx does the same
(`docker/nginx.conf`).

```bash
npm install
npm run dev      # http://localhost:5173
npm run build    # type-check and production build
npm run lint
npm test         # vitest unit tests
```

## Structure

| Path | Purpose |
|---|---|
| `src/api/jobs.ts` | The only module that calls the backend. Types mirror `src/backend/schemas.py` |
| `src/navigation.ts` | Hash routing: `#/jobs/<id>` opens a job; the last opened job id is kept in `localStorage` |
| `src/components/ResultsViewer.tsx` | Job status, progress, cancellation, errors and results (DIP-48) |
| `src/components/TrackOverlayPlayer.tsx` | Video with track boxes drawn on the presented frame |
| `src/components/overlayGeometry.ts` | Letterbox and frame/time maths, covered by unit tests |
| `src/components/JobHistory.tsx` | Recent jobs (`GET /api/jobs`) to reopen older results |
| `src/api/aa/` | Annotation types, validation, label-file export/import and draft storage (DIP-50) |
| `src/components/aa/` | Annotation screen (DIP-50) |

## Results viewer (DIP-48)

- After `POST /api/jobs` the app navigates to `#/jobs/<id>`. A page reload keeps
  the job; older jobs are opened from **Recent analyses** (header link, `#/recent`).
- Status comes from Server-Sent Events (`/api/jobs/{id}/events`). If the stream
  breaks before a final status, the client polls `GET /api/jobs/{id}` every second.
- After `done` the viewer loads `/api/jobs/{id}/video` and `/api/jobs/{id}/tracks`.
  There is no demonstration data in the viewer.
- Track boxes are `[frame, x, y, width, height]` in original-frame pixels
  (`width`/`height` of the tracks response). The video is shown with
  `object-fit: contain`; boxes are mapped into the letterboxed area and redrawn
  on resize, zoom and fullscreen. Boxes exist only on frames where the object was
  observed; nothing is interpolated.
- The shown frame is `floor(mediaTime × fps)`, taken from
  `requestVideoFrameCallback` where available. Frame-step buttons seek to the
  middle of a frame interval.

Known limitations: the frame mapping assumes constant frame rate and a video
timeline that starts at 0 s. The browser must be able to decode the uploaded
codec (H.264 MP4 is safe; MPEG-4 Part 2 `mp4v` files are not played by Chrome).
`MOVDET_PROCESSOR=stub` returns empty tracks by design.

## Interaction annotation (DIP-50)

Open a finished job and press **Mark moments (annotate)** (`#/jobs/<id>/annotate`).
Create the job with `person` and `laptop`/`backpack`/`suitcase` so that the
objects have tracks.

1. **Recording**: `source_video_id`, `session_id` and the annotator name. The name
   is used only in the export file name (`<source_video_id>.<annotator>.json`);
   the schema has no annotator field.
2. **Participant and object IDs**: bind `person_01`, `laptop_01`, … to the tracker
   IDs of this job. This becomes `track_ids`.
3. **Episodes**: pickup, handover or no event. Step frames with the buttons or
   ←/→ (Shift: 10 frames) and press *Set = frame N* for first contact, receiver
   contact (handover) and completion. Times are stored as `frame / fps` seconds.
   Cancelled actions are `no_event` + `cancelled`; unknown outcomes are
   `no_event` + `ambiguous`; hidden moments get a best estimate,
   `review_required`/`ambiguous` and a note.
4. **Validation** runs on every change: `annotation.schema.json` (ajv), the rules
   of the training loader `src/data/aa_labels.py` and checks against the job
   (times inside the video, tracker IDs in its tracks). Errors block export.

Drafts are saved automatically per job in this browser through
`src/api/aa/annotations.ts` (`ANNOTATION_STORE = "local"`; there is no annotation
backend). **Export JSON** writes the hand-off file read by the training loader:

```json
{ "source_video_id": "...", "session_id": "...", "track_ids": { "person_01": 1 },
  "annotations": [ /* objects valid against annotation.schema.json */ ] }
```

A second annotator reviews by importing the file (**Import JSON…**), correcting it
and exporting it again. `src/api/aa/annotation.schema.json` is a copy of
`docs/schemas/action-anticipation/annotation.schema.json` (the Docker build only
copies `frontend/`); a unit test fails if they differ. The export fixture in
`src/api/aa/__fixtures__/` is checked by `tests/test_frontend_label_export.py`
with the real loader.

## Forecast settings (DIP-55)

The upload screen has a **Source** switch (video file or configured camera) and a
**Forecast mode** block. Forecasting is off by default; then the request has no
`features`/`anticipation` keys, so job creation also works on a backend without
DIP-52/58.

| UI | Sent to the backend |
|---|---|
| Extract pose/interaction features + target objects | `features.enabled`, `features.target_classes` (laptop/backpack/suitcase); `person` and the targets are added to `classes` |
| Forecast pickup / handover | `anticipation.enabled`, `model_id`, `device` (GRU), `horizons_s` (0.5/1/2, limited to the selected model's horizons from `GET /api/anticipation/models`) |
| Show actions pickup/handover | Nothing: a display filter kept in this browser; the model always scores both |
| Camera source, vision device | `POST /api/cameras` `source_id`, `device` with the same `settings` |

Client checks mirror `src/backend/schemas.py`; backend errors are shown with
their detail: 422 messages, 503 `detail.code` (e.g. `model_not_found`,
`device_unavailable`), 404/409 for cameras. The last form is restored per source
from localStorage; **Reuse these settings** in the viewer copies a job's stored
settings back into the form. A started camera shows its status, `error_code` and
stored settings (live view: DIP-59).

For a finished job with anticipation the viewer reads `GET /api/jobs/{id}/forecasts`
(NDJSON). Each `forecast_frame` line is validated against
`src/api/aa/runtime-forecast.schema.json`, a copy of
`docs/schemas/action-anticipation/runtime-forecast.schema.json` from the
`DIP-58-team-integration` branch; the copy-equality test runs once that file is
in `docs/schemas`. The summary keeps `no_event` and `insufficient_data` apart,
lists insufficient-data reasons (warm-up, disappeared object, possible ID switch…)
and shows scores as `score 0.71 (threshold 0.60)` — a softmax score, never a
percentage or calibrated probability.

## Live camera view (DIP-59)

Start a camera on the upload screen (**Camera** source, DIP-55 settings); the app
opens `#/cameras/<id>`. The screen has **Stop camera** and, after a stop or
failure, **Start again with the same settings** (the stored `CameraStart` of the
session). There is no separate source picker on the live screen.

- `src/api/cameraStream.ts` opens `ws(s)://<host>/api/cameras/{id}/stream`
  (Vite proxies it with `ws: true`; nginx already forwards WebSocket upgrades).
  Frames are handled one at a time: decode the JPEG, draw it with the detections
  and poses of the same message, then send
  `{"type":"ack","sequence","frame_id","connection_id"}` with that frame's integers.
  The viewer reconnects with backoff after an abnormal close; close 1000 (camera
  ended) and 1008 (policy: unknown session, client limit, protocol) are not retried.
  Only one viewer connection per camera exists in a tab.
- Boxes are `box_xyxy` in original-frame pixels (`width`/`height`); the JPEG is a
  proportional preview (`preview_width`/`preview_height`) letterboxed into the stage
  with `containRect`. Keypoints below 0.5 confidence are not drawn.
- `src/components/live/liveState.ts` decides what is shown. The frame and overlays
  are cleared on `reconnecting`, a new `connection_id`, stop, failure, viewer socket
  loss or no message for 2 s; a server `stale` flag or an expired local
  `fresh_for_ms` budget dims the last image without overlays ("Not live"). Frames
  of an older connection are never drawn.
- The side panels show frame IDs, local frame age, server metrics and session
  counters (frames, discards, server skips, viewer reconnects, connection changes,
  max draw time) for long-session checks.

Native backend on Windows (the Docker container cannot open a host webcam): run
`uvicorn src.backend.app:app --host 127.0.0.1 --port 8000` in a Python 3.11 venv
with `requirements.txt` and `requirements-ml.txt`, then use `npm run dev`. An RTSP
source can be registered in `config/cameras.local.json` (see
`docs/action-anticipation/dip-56.md`).

## Forecasts and alerts on video (DIP-61)

Forecast cards on screen and persistent alerts are separate:

- **On-screen forecast groups** (`src/components/aa/forecastGroups.ts`) follow the DIP-60
  grouping rule so cards match history: only `state = forecast` records; one group per
  source/connection + object + people + action + horizon + model + threshold; a record
  joins a group when observed at most `alerts.grouping_window_s` (default 1 s) after its
  last one. The **first forecast is immutable** — the card shows its frame, observation
  time, UTC `issued_at`, `score (threshold)` and the horizon ("Pickup expected in 1 s");
  later forecasts and the peak score are shown as context only. A card ends when source
  time passes its `horizon_end_time_s` (live: also when `remaining_horizon_s` elapses
  locally) and is never presented as an action that happened.
- **Saved alerts** come from the DIP-60 history API (`src/api/aa/alerts.ts`, types from
  `alert.schema.json`, copied to `src/api/aa/alert.schema.json` with an identity test).
  Live packet `alert_ids` are references: each is read once with `GET /api/alerts/{id}`
  and shown as "Saved to history · alert <id>" on the matching card; they never create
  notifications. Finished jobs list their saved alerts (`GET /api/alerts?source_kind=file&run_id=<job>`).
- Live camera: while a group is active, boxes whose track IDs (`object_id`, `person_ids`)
  are present in the current frame of the same connection are highlighted with
  "issued at frame N"; a missing ID is not highlighted; a new `connection_id`, stop or
  failure drops all groups and references.
- Recording: boxes are highlighted only on the frame where a forecast was issued; the
  "Forecasts at t" panel uses only forecasts observed up to the current video time.

**Forecast mode → Save alerts and evidence clips** sends `settings.alerts` exactly as
`AlertSettings` (`enabled`, `actions`, `object_classes`, `min_score`,
`grouping_window_s`, `save_clips`, `pre_roll_s`, `post_roll_s`, `max_clip_s`). It is off by
default and then omitted; enabling it also enables forecasting and features. Client
checks mirror `src/backend/alert_models.py`. Alert actions are a backend setting; the
pickup/handover display filter only hides results on screen.

## Forecast log and evidence review (DIP-62)

"Alert log" in the header opens `#/alerts`, the DIP-60 history. Full behaviour, routes and
limits: [docs/action-anticipation/dip-62.md](../docs/action-anticipation/dip-62.md).

- **Log:** all contract filters (`source_kind`, `run_id`, `source_id`, `action`,
  `object_class`, `model_version`, `min_score`, `confirmation`, `clip_state`,
  `since`/`until`) kept in the URL; time bounds are the first UTC issue time, entered in
  the browser timezone and sent with an explicit offset; "Load more" follows
  `next_cursor` with unchanged filters.
- **Detail** (`#/alerts/<id>`): the immutable first forecast (issue time, observation
  time/frame, score and threshold, model, data quality), context (count, peak score,
  last observation), source and policy, review history.
- **Clip:** 202 pending/encoding is re-checked every second (with "Stop waiting");
  200/206 ready/partial opens the player at the forecast moment with a timeline marker,
  before/after seconds and gaps; 409 disabled/failed/interrupted and 404 missing are
  explained. File alerts link to `#/jobs/<run>?t=<seconds>`.
- **Review:** PATCH with `expected_revision`; a 409 revision conflict reloads the alert,
  keeps the draft and tells the user.
- **Export:** JSON/CSV of the current filters, one page or all pages (cursor-following,
  progress, cancel, 100-page limit).

Code: `src/api/aa/alerts.ts`, `src/components/alerts/`. Without trained GRU weights the
backend returns 503 for alert-enabled runs, so the log stays empty; the behaviour is
covered by unit tests with fixtures that validate against `alert.schema.json`.
