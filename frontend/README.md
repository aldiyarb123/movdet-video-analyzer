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
