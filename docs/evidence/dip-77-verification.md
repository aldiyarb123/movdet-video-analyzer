# DIP-77 verification

Date: 24 December 2026 (Asia/Almaty). Branch: `DIP-77-error-review`.
Base: `7c87377` (`main` after PR #50–#53). Checked commit: `8f4e741` (all code and
documentation commits of the branch; this evidence file is added after it).

**Not yet done: a check on Aldiyar's reviewed error list.** Every result below comes from
synthetic fixtures. No real `review-errors.json` or `validation-errors.json` has been opened
in the screen yet. When Aldiyar provides the file, it will be opened in the screen and the
actual counts will be added here in a separate commit (horizons, missed events and false
alerts per horizon, cases with a playable clip, missing evidence, and unknown cause). The
file will not be committed.

## Automated results

```text
npm run build        (frontend/)
exit code 0 — tsc -b and vite build; bundle 584.64 kB JS (173.18 kB gzip), 25.59 kB CSS.
Vite prints its advisory "Some chunks are larger than 500 kB" warning; it also appears on
the base commit. The build succeeds.

npm run lint         (frontend/)
exit code 0 — eslint, no problems reported

npm test             (frontend/)
16 test files, 226 passed, exit code 0 (1.77 s); 15 files / 212 tests before this branch
```

Frontend environment: Windows 11, Node 26.15.0, npm 11.21.3, Vitest 5.1.2.
`pytest` was not run because DIP-77 changes no Python code, backend or schema.

## What the new tests cover (`frontend/src/api/aa/modelErrors.test.ts`, 14 tests)

The fixtures follow the layout of `write_evidence` + `link_cases` in
`src/evaluation/aa_evidence.py`. They are synthetic and are not Aldiyar's list.

- **Format**: a valid file is read with horizons in numeric order. Unknown top-level and
  case fields are kept. Counts per kind and filter options are correct.
- **Invalid files**: non-JSON, a JSON array, a different `format`, missing `horizons`. Each
  invalid field is reported with its path: kind, string track ID, non-integer person track,
  non-string cause, `time_s` outside the clip interval, a non-numeric horizon key and a
  non-list horizon.
- **Links**: an external `https://` clip URL, a protocol-relative `//` URL and a
  `javascript:` viewer link are all rejected.
- **Empty lists**: an empty horizon map and an empty horizon are both valid and produce no
  cases.
- **Filters**: kind, action and source, alone and combined. Indices in the file are kept.
- **Cause and edits**: `null` becomes "Cause unknown" and a blank input becomes `null`. The
  export changes only `review_status` and `observed_cause` of edited cases, every other
  field stays identical, the export parses again, and the imported report is not modified.
  The export file name is checked.
- **Clip states**: the interval is read from `#t=`, or from the case without a fragment.
  The tested states are: checking → playable; `clip_url` null → missing (names the source);
  HTTP 404 → missing; HTTP 500 → missing with status; media error → missing; network → error.
- **Probe**: one-byte `Range` request; 206 → ok, 404 → http 404, rejected fetch → network.
- **Route**: `#/errors`.

## Manual check in the browser (24 December 2026)

Setup: the Vite dev server and the API already running locally on this machine. Only GET
requests were made to the API. The job `05d69b458c22` (`MotionScope-app-test-h264.mp4`,
120 frames at 12 FPS, 10 s) was already in its job list. A synthetic file
`fixture-review-errors.json` (not committed) had horizon `1` with three cases and an empty
horizon `2`:

| Case | Links | Observed |
|---|---|---|
| false alert, pickup, 4.00 s, clip 2–6 s | job `05d69b458c22` | Video opened at 2.00 s (duration 10 s, readyState 4). Played from 5.5 s, it paused at 6.04 s. "Go to event time" moved to 4.00 s. Marker at 4.00 s on the interval bar |
| missed event, handover, 7.00 s | job `missing000000` (does not exist) | "Evidence missing — The linked video was not found on the server (HTTP 404)…" |
| missed event, pickup, 3.00 s | `clip_url`/`viewer_url` null | "Evidence missing — clip_url is null: no application job is linked to source fixture_unlinked…"; "No viewer link: viewer_url is null…" |

Also observed:

- Tabs: "Horizon 1 s · 2 missed · 1 false" and "Horizon 2 s · 0 missed · 0 false". Horizon 2
  shows "No errors at this operating point."
- Type filter "False alerts": 1 of 3 cases.
- Null causes are shown in italics as "Cause unknown". The case with a cause shows
  "obscured wrist".
- Typing a cause marked the row "edited" and changed the export hint to "1 case(s) edited
  locally". Clearing the field restored "Cause unknown" and "No local edits."
- Opening `/#/jobs/05d69b458c22?t=4.000` (the case's `viewer_url`) put the results viewer
  video at 4.04 s.
- An invalid file (`kind: "late"`, `time_s: -1`, other fields missing) listed 12 path-specific
  problems.

Two defects were found during this check and fixed before commit `c54d54f`:

1. The upload area kept the 225 px height of the main page because `App.css` loads later
   with equal specificity. It is now 96 px.
2. The viewer link opened in the same tab, and a hash change does not trigger
   `beforeunload`, so unsaved review edits would have been lost. The link now opens in a
   new tab (`target="_blank"`, `rel="noopener noreferrer"`, confirmed in the DOM).

Not checked manually: the "Export reviewed JSON" download in the browser (the serialized
content is covered by the unit tests), a browser media decode error, and an unreachable API
server (both covered by unit tests of `clipState`/`probeClip`).
