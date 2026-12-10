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
  the job; older jobs are opened from **Recent Jobs**.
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

Open a finished job and press **Annotate interactions** (`#/jobs/<id>/annotate`).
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
