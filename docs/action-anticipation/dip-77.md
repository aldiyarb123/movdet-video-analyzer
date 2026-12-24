# DIP-77: review missed events and false alerts in the interface

Issue: [DIP-77](https://movdet-video-analyzer.youtrack.cloud/issue/DIP-77).
Owner: Asylkhan. Branch: `DIP-77-error-review`. Related: DIP-70/71 (validation and the
error list, [dip-70-71.md](dip-70-71.md)), DIP-48 (results viewer).

DIP-77 adds a frontend screen to review a model's missed events and false alerts against
their video. It adds no backend code, no API endpoint and no schema change. The error list
is imported from a file, and local review edits are exported as a new file.

**Status of the evidence.** The screen has been checked only with synthetic fixtures (see
[DIP-77 verification](../evidence/dip-77-verification.md)). It has **not** yet been checked
on Aldiyar's reviewed error list (`review-errors.json` / `validation-errors.json` from a
real run). When that file is available, it will be opened in the screen and the actual
counts added to the evidence in a separate commit. The file itself stays outside Git.

## 1. Input: `motionscope-model-errors-v1`

The file is written by `src/evaluation/aa_evidence.py`:

- `write_evidence` produces `validation-errors.json` with `clip_url` and `viewer_url` set to
  `null`;
- `python -m src.evaluation.aa_evidence --report validation-errors.json --jobs
  private-job-map.json --out review-errors.json` (`link_cases`) fills both links for sources
  that have a matching application job ([dip-70-71.md](dip-70-71.md), step 5).

```json
{
  "format": "motionscope-model-errors-v1",
  "run_id": "…", "purpose": "…", "split": "val",
  "operating_point": "GRU artifact's per-action thresholds",
  "horizons": {
    "1": [
      {
        "kind": "missed_event",
        "source_video_id": "take", "object_track_id": 3, "person_track_ids": [1],
        "action": "pickup", "time_s": 4.0, "clip_start_s": 2.0, "clip_end_s": 6.0,
        "clip_url": "/api/jobs/job1/video#t=2.000,6.000",
        "viewer_url": "/#/jobs/job1?t=4.000",
        "review_status": "needs_review", "observed_cause": null
      }
    ]
  }
}
```

The import (`frontend/src/api/aa/modelErrors.ts`, `parseModelErrors`) checks the file in the browser
and lists every problem with its path, for example
`horizons["1"][0].kind must be "missed_event" or "false_alert".` The checks are:

- the file is JSON and an object; `format` is exactly `motionscope-model-errors-v1`;
- `horizons` is an object whose keys are horizons in seconds and whose values are lists;
- each case has every field above with the right type: integer track IDs, non-negative
  seconds, non-empty `review_status`, and `observed_cause` as a string or `null`;
- `clip_start_s ≤ time_s ≤ clip_end_s` with a non-empty interval;
- `clip_url` is `null` or a same-origin path, and `viewer_url` is `null` or an application
  link (`/#/…` or `#/…`). This is the form `link_cases` writes. It also stops an imported
  file from loading media from another site or opening a `javascript:` link.

Fields the screen does not know are kept as they are, so an export does not drop them. If a
file is rejected, the previously loaded file stays on screen.

## 2. Screen `#/errors`

Header link **Model errors** (`frontend/src/components/aa/ErrorReviewScreen.tsx`).

- **Import**: choose or drop the JSON file. The screen shows `run_id`, `purpose`, `split`,
  `operating_point` and the SHA-256 of the imported bytes. The file is read only in the
  browser and is not uploaded.
- **Horizons**: one tab per horizon with counts ("Horizon 1 s · 2 missed · 1 false").
- **Filters**: type (missed event / false alert), action and source. The menus offer the
  values that occur in the file.
- **Table**: type, action, source, `time_s`, object track / person tracks, `review_status`
  and `observed_cause`. Missed events and false alerts differ in more than colour: a purple
  dashed badge "○ Missed event" against an orange solid badge "▲ False alert", plus a
  matching row edge. A `null` cause is shown as *Cause unknown*. The screen never derives a
  cause.
- **Empty states**: a file with no horizons, or a horizon with no cases, shows "No errors at
  this operating point". If only the filters exclude everything, it shows "No cases match
  the filters".

## 3. Supporting clip and viewer link

Selecting a case opens its detail panel (`ErrorClipPlayer.tsx`):

| Situation | What the panel shows |
|---|---|
| `clip_url` is `null` | **Evidence missing**: no application job is linked to source `<id>` |
| Video request returns 404 | **Evidence missing**: video not found on the server (HTTP 404); the job may be deleted or mapped to the wrong source |
| Other HTTP error | **Evidence missing** with the status code |
| Browser cannot play the file | **Evidence missing** with the media error (decode / unsupported format / network) |
| API server not reachable | **Cannot check the clip** with the reason and a Retry button |
| Video available | Player opened at `clip_start_s`, paused at `clip_end_s`, marker at `time_s` |

Before playing, the panel requests one byte (`Range: bytes=0-0`). This tells a missing
video from a playable one without downloading the file. The interval is read from the
URL's `#t=start,end` fragment, falling back to `clip_start_s`/`clip_end_s`. The player then
seeks to the start itself and pauses at the end. "Go to event time" pauses at `time_s`, and
"Replay interval" plays from the start. The pause is triggered by `timeupdate`, which fires
about every 250 ms, so playback can stop up to about a quarter of a second after
`clip_end_s` (6.04 s for a 6.00 s end in the manual check).

**Open in viewer at *t* s** opens `viewer_url` (the DIP-48 results viewer at `?t=`) in a
new tab. The imported file and unsaved edits stay on the review screen. If `viewer_url` is
`null`, the panel says so instead of showing a link.

## 4. Local review and export

The detail panel has two fields: `review_status` (free text, suggestions `needs_review`,
`reviewed`) and `observed_cause`. An empty cause field means `null`. It is never stored as
an empty string. The hint asks the reviewer to record only what the frames show. Edited
rows are marked "edited". The page warns before it is closed or reloaded with unsaved
edits, and asks before a new file replaces them.

**Export reviewed JSON** writes the same format (two-space indentation and a trailing
newline, like the Python writer) as `<name>-reviewed.json`. It changes only
`review_status` and `observed_cause` of the edited cases. Edits are not stored in the
browser or on a server.

## 5. Limits

- Nothing is persisted: no backend stores the list or the review. The exported file is the
  record.
- The screen shows the cases that issue matching produced. It does not recompute matching
  or infer causes (DIP-70/71).
- A playable clip depends on the job holding the same untrimmed source that the error list
  refers to (DIP-70/71). The screen cannot verify that.

## Code

| Path | Purpose |
|---|---|
| `frontend/src/api/aa/modelErrors.ts` | Format check, filters, edits/export, clip URL and clip state, one-byte probe |
| `frontend/src/api/aa/modelErrors.test.ts` | Parsing, invalid files, empty lists, filters, export, clip states, probe, route |
| `frontend/src/components/aa/ErrorReviewScreen.tsx` | Import, horizons, filters, table, detail, export |
| `frontend/src/components/aa/ErrorClipPlayer.tsx` | Clip player and missing-evidence states |
| `frontend/src/components/aa/ErrorReview.css` | Styles |
| `frontend/src/navigation.ts`, `components/AppHeader.tsx`, `App.tsx` | `#/errors` route and header link |

Verification: [DIP-77 verification](../evidence/dip-77-verification.md).
