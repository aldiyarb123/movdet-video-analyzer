# DIP-74: searchable object-event timeline in the viewer

Issue: [DIP-74](https://movdet-video-analyzer.youtrack.cloud/issue/DIP-74) (part of DIP-66).
Owner: Asylkhan. Branch: `DIP-74-object-event-timeline`. Uses the DIP-68 search
([dip-68.md](dip-68.md), owner Alikhan). No backend or schema change.

## What the viewer shows

The results viewer (`#/jobs/<id>`) has an **Object events** panel under the video.

1. **Choose the item.** Click a laptop, backpack or suitcase box on the video (the cursor
   becomes a pointer over such a box; overlapping boxes resolve to the smallest), or click
   its track in the track list, or pick it in the *Item* selector. Choosing an item runs the
   search at once. Without an item, the search uses the *Class* only.
2. **Filters** (DIP-68 query parameters): class, `start_s`/`end_s` (with "now" buttons that
   take the current video time), kinds (`touch`, `pickup`, `handover`), sources
   (`annotation`, `alert`, `contact`) and *Include unconfirmed annotations*
   (`include_unreviewed`). The interval includes **both edges**; start after end is refused in
   the browser. Touch-rule parameters keep the server defaults, and the values used are shown
   from the response `query`.
3. **Timeline:** one lane per source, the whole video on the horizontal axis, the searched
   interval shaded, a cursor at the current time.
   - *Annotations* and *Detected touches*: a solid span `start_s…end_s` with a tick at
     `contact_s` (for a handover the receiver's first contact).
   - *Forecasts*: a hatched, dashed **prediction window** `predicted_window.from_s…to_s` without
     a contact tick. The score is shown as `score 0.80 (softmax, not a probability)` and never
     as a percentage. A forecast is never drawn or described as an observed event.
   - Unconfirmed annotations are dotted and carry their `review_state`
     (review required / review pending / ambiguous).
   - A lane whose source is not available for the job is hatched and labelled; the backend
     `notes` explain why (no stored labels, alerts not enabled, no features).
4. **Event list** under the timeline, in the server order (sorted by `time_s`; the client does
   not re-sort). Handovers name both participants: `giver #1 → receiver #2`; handover
   forecasts list both people with "role unknown".
5. **Selecting an event** (timeline or list) seeks the original video to `time_s` in the same
   viewer and emphasizes the item and the participants by tracker ID with their role
   (`actor`, `giver`, `receiver`, `person`). The detail card shows the times and frames, and:
   - *Open alert* (`#/alerts/<alert_id>`, where the evidence clip plays) for forecasts;
   - *Open clip* when `clip.url` is present (otherwise the clip state);
   - *Link to this moment* (`viewer_url`).

`time_s` is the contact for annotations (handover: receiver's first contact), the first
contact sample for touches and the forecast time for alerts. Seeking uses the same
frame rule as the rest of the viewer (`frameAtTime`, DIP-76).

### States

| State | What the user sees |
|---|---|
| No search yet | "No search yet." |
| Loading | "Searching object events…" (a newer search replaces an older one; late answers are ignored) |
| No matches (200, empty) | "No matching events…" with the hint to change filters or include unconfirmed annotations, the lanes and the backend notes |
| 404 | "Job not found. It may have been deleted." |
| 409 | "The job is not finished, so its events cannot be searched yet." + backend text |
| 422 | "Invalid search: " + backend text (string or validation list) |
| Backend unavailable | "The API server is unavailable…" with *Retry* |
| Invalid response | The contract violation, e.g. a forecast with `contact_s` |

## Response contract

Types in `frontend/src/api/aa/objectEvents.ts` follow `ObjectEventResponse`
(`src/backend/object_events.py`) field by field. The response is checked at runtime; a
forecast with `contact_s ≠ null` or without `predicted_window` is rejected as a contract
violation. The reference responses in
[examples/object-events.example.json](examples/object-events.example.json) (`examples.events`
and `examples.empty`, validated by the backend test) are the fixtures of the frontend tests.
No field was missing for the timeline, so the contract was not changed.

## Annotation store (follow-up of DIP-68)

`frontend/src/api/aa/annotations.ts` now uses the server store (`ANNOTATION_STORE = "api"`):

- **Open:** `GET /api/jobs/{id}/annotations`. An unsaved local draft is opened first (it holds
  work that is not on the server yet) and the server copy is offered ("Open the server copy
  instead"). Otherwise the server copy opens; without one, a local draft or an empty file.
  If the server is unavailable, the local draft is used and the reason is shown.
- **Autosave** stays local (`localStorage`), because the server validates the whole file and
  unfinished work would be rejected.
- **Save to server:** `PUT` of the normalized, validated label file (the same JSON as
  *Export JSON*). Errors: 422 `invalid_label_file` lists the backend `errors` (the previous
  server copy is kept), 409, 413, 404, unavailable server. After a successful `PUT` the local
  draft is marked as synced.
- **`reviewed` flag:** the screen does not set it (review is `annotation_status`, DIP-76). If a
  stored file already has `reviewed`, it is shown and kept when saving.
- `http.ts` now reads `detail.errors[]` (DIP-68 422) into the error message; other endpoints
  are unaffected.

The object-event search reads only the server copy, so labels appear in the timeline after
*Save to server*.

## Limits

- Per job only (as DIP-68). The jobs on the development backend have no item tracks, features,
  alerts or stored labels, so on real data only the empty state and validation were seen
  (see verification); the event drawing is covered by tests on the reference response.
- A click on an item box that overlaps the native video controls selects the box.
- Touch-rule parameters cannot be changed in the panel (server defaults).

## Code

| Path | Purpose |
|---|---|
| `frontend/src/api/aa/objectEvents.ts` | Types, response check, query, errors, presentation helpers |
| `frontend/src/components/aa/objectEventTimeline.ts` | Lane layout, seek frame, derived search state |
| `frontend/src/components/aa/ObjectEventsPanel.tsx`, `ObjectEvents.css` | Panel, timeline, list, detail |
| `frontend/src/components/TrackOverlayPlayer.tsx`, `overlayGeometry.ts` | Clickable item boxes (`hitTestBox`), emphasized participants |
| `frontend/src/components/ResultsViewer.tsx` | Panel placement, item selection |
| `frontend/src/api/aa/annotations.ts`, `components/aa/AnnotationScreen.tsx` | Server label store with local draft |

Verification: [DIP-74 verification](../evidence/dip-74-verification.md).
