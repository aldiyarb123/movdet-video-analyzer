# DIP-62 verification

Date: 10 December 2026 (Asia/Almaty). Branch: `DIP-62-forecast-log`.
Base: `6fd58d5` (`main` after PR #38, DIP-61). Checked commit: `52bb136`
(all code and documentation commits of the branch; this evidence file is added after it).

## Automated results

```text
npm run build        (frontend/)
exit code 0 — tsc -b and vite build; bundle 499.24 kB JS (149.03 kB gzip), 17.20 kB CSS

npm run lint         (frontend/)
exit code 0 — eslint, no problems reported

npm test             (frontend/)
11 test files, 126 passed, exit code 0 (1.41 s)

python -m pytest -q  (repository root)
298 passed, 1 skipped, 1 existing Starlette/httpx deprecation warning, 65.24 s, exit code 0
```

Frontend environment: Windows 11, Node 26.15.0, npm 11.21.3, Vitest 5.1.2.

The Python suite ran in a disposable container (`docker run --rm`) from the existing
local `motionscope-api` image with the branch working tree mounted at `/repo`, so the
branch code was tested rather than the code baked into the image. The image predates
DIP-60, therefore `pip install --user -r requirements.txt` ran inside the container
first. Environment inside it: Python 3.11.18, pytest 9.2.0, FastAPI 0.166.0, PyTorch
2.15.0+cpu, Ultralytics 8.4.231, NumPy 2.4.6, OpenCV 5.1.0. A first attempt failed
because the dependency installation inside the container exited with code 1 and 17 test
modules could not be collected; the repeated run installed the dependencies (exit 0)
and produced the result above. DIP-62 changes no Python code.

The 26 new frontend tests (`src/api/aa/alertReview.test.ts`,
`src/components/alerts/alertLog.test.ts`) cover, with fixtures that validate against
`alert.schema.json` and `runtime-forecast.schema.json`:

- manual review: `PATCH` body with `expected_revision`; 409
  `confirmation_revision_conflict` exposed as a code and readable text;
- clip states: 202 `pending`/`encoding` with retry seconds, 200/206 `ready`/`partial`
  from `X-Clip-Completeness` with a one-byte range request, 409
  `disabled`/`interrupted`, 404 `clip_missing`, and 404 for an unknown alert;
- exports: CSV record counting with quoted line breaks, merging CSV pages with one
  header and JSON pages into one `alerts-v1` envelope, following `X-Next-Cursor` with
  unchanged filters and progress, the page limit (truncation) and cancellation;
- error texts for backend unavailable, `alert_storage_unavailable` and 422;
- filters ↔ URL round trip for all 11 contract filters, reload through the route,
  dropping invalid values, timezone conversion of `since`/`until` and client checks;
- routes `#/alerts`, `#/alerts/<id>`, `#/jobs/<id>?t=`;
- forecast moment inside a clip from `sample_timestamps_s`/`start_s`, coverage and
  before/after seconds, no target outside coverage, clip position → source time;
- the immutable first issue: refreshing an alert with later observations, a higher
  peak, a review and a new `updated_at` keeps issue time, observation time, frame,
  score, threshold and horizon; seeking does not change the forecast moment;
- log pagination with the same filters and `next_cursor`.

## Manual checks

Not yet performed in a browser by the author. The backend running locally on port
8000 during this work was built before DIP-60 (`GET /api/alerts` returned 404), and
Docker was used only for the test run above. The manual steps for the empty history,
API errors, filters/URL persistence and exports with a DIP-60 backend are listed in
the PR; their results will be added here when they have been carried out.

## Limits and remaining work

- No trained GRU weights are installed. Alert-enabled requests return HTTP 503
  (`model_not_found`), so no real alert or evidence clip has been displayed. Live
  alerts, clip playback at the forecast moment and review on real data will be
  verified after the weights are installed.
- The usability test was conducted on 24 December 2026 with three participants outside
  the development team, using adapted tasks without alerts (no trained model). The
  original tasks T1–T10 with real alerts were not conducted. Results and fixes are below
  and in [usability-test.md](../action-anticipation/usability-test.md).
- No action-quality, probability or usability claim follows from these checks.

## Usability results and fixes (24 December 2026)

Branch `DIP-62-usability-results`, base `7c87377`. Results recorded in `c5aa969`. The
fix commits are listed per difficulty in
[usability-test.md](../action-anticipation/usability-test.md#difficulties-fixes-and-re-checks).

- Participants: P01–P03, students outside the team. Adapted tasks T1–T7 all completed;
  2 of 21 attempts needed an assist (P02: T3, T7).
- SUS: P01 77.5, P02 60.0, P03 77.5. Mean 71.7 (target NFR-04: 68). This is a pilot with
  three participants.

```text
npm run build   (frontend/)  exit 0 — 575.65 kB JS (170.76 kB gzip), 24.33 kB CSS; the
                             existing ">500 kB chunk" advisory remains
npm run lint    (frontend/)  exit 0
npm test        (frontend/)  17 files, 228 passed (15 files / 212 before the branch)
```

`pytest` was not run because no Python code changed. New tests cover the empty-log text (model missing,
model installed, empty log against filtered log, unknown state), the person hint, event
sentences (pickup, touch, handover giver/receiver, forecast stays a prediction), the
track-absence note (before, gap, after, no FPS), the annotation guide (first visit,
dismissal, broken storage) and the `#/recent` route.

Manual check in Chrome on 24 December 2026, with the local Vite dev server and API
(`GET /api/anticipation/models` → `model_unavailable`; only GET requests were made):

- `#/alerts`: "No saved alerts — This is the right page…" plus the no-model reason. With
  `action=pickup` it showed "The log itself is empty — this is not caused by the filters."
  The "⬇ Export alerts" card shows "Download CSV" as the primary button.
- Results viewer for job `05d69b458c22` (seven person tracks, no items): the heading shows
  "✎ Mark moments (annotate) →" (primary) and "⬇ Export this job's alerts (CSV)", which
  opened `#/alerts?run_id=05d69b458c22` with the run filter filled in.
- Clicking the #2 person box on the video selected it and showed the person hint (in
  view, with the "no item visible" wording because the job has no items). Track #1 at
  9.9 s showed "Track #1 (person) not detected in this frame — it was last seen at 4.17 s."
- The header "Recent analyses" opened `#/recent`, scrolled to the end of the page and
  highlighted the "Recent analyses (processed videos)" card.
- Annotation screen: the guide appeared on the first visit. "Got it" hid it and stored the
  flag, and "? How to mark a moment" showed it again. The flag was then removed so that
  the browser is back in first-visit state. Tooltips on the file and episode buttons are
  present.

Not checked manually: event rows, the "▶ Go to" button and item buttons in the person
hint with real item events. The local job has no laptop, backpack or suitcase tracks, so
these are covered only by unit tests. The re-check with participants is still to be done.
