# DIP-74 verification

Date: 23 December 2026 (Asia/Almaty). Branch: `DIP-74-object-event-timeline`.
Base: `99564aa` (`main` after PR #46, DIP-76; DIP-68 merged earlier). Checked commit: `62d8681`
(all code and documentation commits of the branch; this evidence file is added after it).

## Automated results

```text
npm run build        (frontend/)
exit code 0 — tsc -b and vite build; bundle 545.03 kB JS (162.16 kB gzip), 21.87 kB CSS
Vite prints its advisory "Some chunks are larger than 500 kB" warning; the build succeeds.

npm run lint         (frontend/)
exit code 0 — eslint, no problems reported

npm test             (frontend/)
14 test files, 194 passed, exit code 0 (1.34 s); 161 before this branch
```

Frontend environment: Windows 11, Node 26.15.0, npm 11.21.3, Vitest 5.1.2.
`pytest` was not run: DIP-74 changes no Python code, backend or schema.

Note: commit `6ab64d6` was made while `npm run lint` reported two unused parameters in a
test file; they were fixed in `43f49c3`. The results above are for the final commit.

## New tests (33)

`src/api/aa/objectEvents.test.ts` (22), fixtures taken from
`docs/action-anticipation/examples/object-events.example.json` (`examples.events`,
`examples.empty`):

- parsing: the reference response and the empty result are accepted; missing notes, unknown
  kind, invalid object class, invalid role and missing `time_s` are rejected; a forecast with
  `contact_s` or without `predicted_window` is rejected; server order is kept (no re-sort);
- lanes: events in the lane of their source; positions in percent; handover tick at the
  receiver's first contact; zero-length events stay clickable inside the track;
- forecasts: drawn as the predicted window without a contact tick; score text
  `score 0.80 (softmax, not a probability)`, never `%`; unknown handover roles stay unknown;
  observed events are not predictions;
- review state: only non-confirmed annotations are marked;
- seeking and highlighting: seek frame at `time_s` (handover receiver contact 11.5 s → frame
  345 at 30 FPS; forecast issue time 9 s → frame 270; clamped to the last frame); item and
  participants with roles; both handover participants named (`giver #1 → receiver #2`);
  smallest item box under the pointer (`hitTestBox`);
- requests: query string; `GET /api/jobs/{id}/object-events` with `fetch` mocked;
- errors: 404, 409, 422 (string and validation list), unavailable server, invalid response;
  derived loading/done/error state ignoring older requests.

`src/api/aa/annotations.test.ts` (11): API store selected; `GET` of the stored file and
`annotations_not_found` → no file; job 404 is an error; `PUT` body equals the exported file;
`reviewed` kept only when present; 422 `invalid_label_file` lists the backend errors; 409, 413
and unavailable server texts; opening order (server copy, unsaved draft first with the server
copy offered, draft fallback while the server is unavailable, empty); synced flag.

## Check against the running development backend

A backend with DIP-68 was already running locally (`/api/health`: processor `pipeline`).
Only `GET` requests were sent; nothing was stored or changed.

| Request | Result |
|---|---|
| `GET /api/jobs/2a02d85f9b9d/object-events?object_class=backpack` | 200, `events: []`, all `sources_available` false, 3 notes |
| `…?object_class=backpack&start_s=5&end_s=1` | 422 `start_s must be <= end_s.` |
| `…/object-events` without object | 422 `Give object_class, object_id or both.` |
| `GET /api/jobs/nope/object-events?object_class=backpack` | 404 `Job not found.` |

The 200 responses of all four jobs on that backend (`include_unreviewed=true`) were parsed by
`asObjectEventResponse` without errors.

Browser check (Chrome, Vite dev server proxied to that backend, job `2a02d85f9b9d`):
the panel showed "No search yet", then after *Search* "0 event(s) for any backpack…", "No
matching events…", three hatched lanes marked "not available for this job" and the three
backend notes. Entering From 5 and To 1 disabled *Search* with "Start must not be after end."
The first look showed the interval band covering the hatching of unavailable lanes; fixed in
`72b9440` and re-checked.

## Not verified yet

- No job on the development backend has laptop/backpack/suitcase tracks, features, alerts or
  stored labels, so clicking an item box, drawn events, seeking from an event, participant
  emphasis, *Open alert*/*Open clip* and *Save to server* were not seen with real data. They
  are covered by the unit tests above and listed in the PR's manual check.
- 409 (unfinished job) and the unavailable-backend state were not reproduced in the browser;
  the running backend was not stopped.
