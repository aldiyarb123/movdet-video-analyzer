# DIP-76: frame-accurate annotation and independent-label comparison

Issue: [DIP-76](https://movdet-video-analyzer.youtrack.cloud/issue/DIP-76) (part of DIP-66).
Owner: Asylkhan. Branch: `DIP-76-label-comparison`. Related: DIP-50 (annotation screen),
DIP-67 (agreement on nine takes).

DIP-76 builds on the DIP-50 annotation screen; it does not replace it. It adds no backend
code and no schema change. This page describes the behaviour that is actually implemented
and the comparison export format to be used with DIP-67.

## 1. Frame-accurate stepping (checked and fixed)

The annotation player steps by one frame (`←`/`→`, buttons) or ten frames (`Shift`). A
seek to frame *k* places the video in the middle of that frame, `(k + 0.5) / fps`; the
shown frame is read back from the presented frame's media time
(`requestVideoFrameCallback`) or `currentTime`. A marked frame is stored as `k / fps`
seconds rounded to 1 ms (`frontend/src/api/aa/time.ts`) and read back with
`round(seconds * fps)`.

**Defect found and fixed.** The presented-frame lookup used `floor(time * fps + 0.001)`.
Containers with a millisecond timebase (MKV/WebM and many phone MP4 files) store frame *k*
at `round(k / fps, 3)` s, up to 0.5 ms *before* `k / fps`. Such a frame was reported as
*k − 1* (for example, at 24 FPS the frame at 0.083 s was shown as frame 1 instead of 2), and
the annotation screen then offered to mark the wrong frame. The same error opened stored
annotation times one frame early. `frameAtTime` now adds 0.6 ms before flooring, which
covers millisecond rounding and stays far below half a frame for any frame rate under
800 FPS (`frontend/src/components/overlayGeometry.ts`).

**Tests** (`overlayGeometry.test.ts`) run every frame 0…99 999 at 24, 25, 29.97, 30, 59.94
and 60 FPS through: seek → shown frame; exact and microsecond-early presentation times;
millisecond-rounded presentation times; stored seconds → frame. Two of these failed
before the fix and pass after it.

**Not established by tests:** whether frame *k* in the browser is the same picture as
OpenCV frame *k* on the server for a particular file (B-frames, edit lists, variable frame
rate). This needs the manual check in §6 with a clip whose frame numbers are burned in.

## 2. Person/object → track binding

`track_ids` still maps each annotation ID to one tracker ID (the schema and the training
loader allow one). Two checks were added:

- The episode editor shows the bound tracker next to every ID, e.g.
  `person_01 → #3 (person)`, also in the giver and receiver selectors.
- Validation warns when a bound track does not exist on a marked frame: the object and
  participants at a pickup's contact and completion; the object and giver at the giver's
  contact; the object and receiver at the receiver's first contact; the object, giver and
  receiver at completion. Example: `person_02 (#2) is not tracked at receiver first contact
  (frame 344; track #2 spans frames 0–340). Check the binding or a tracker ID switch.`
  It uses the track's first and last frame; it is a warning and does not block export.

A tracker ID switch (one real person, two tracker IDs) cannot be represented in
`track_ids`; the warning makes it visible so the annotator can choose the track that covers
the event and note the switch.

## 3. Reviewed flag: `annotation_status`, no new field

Decision (22 December 2026): no schema change.

- New episodes start as **`review_required`** (previously `confirmed`). `confirmed` means
  that the episode was compared with an independent label of the same recording and any
  disagreement was resolved. The editor shows this rule next to the status selector.
- Files that already exist (saved drafts, imported files) are **not changed**; their
  statuses stay as they are.
- `review_required` without notes is no longer a validation warning (it is the normal
  unreviewed state); `ambiguous` without notes still is.
- The record of the review (who compared, both file hashes, whether the labels agree) is
  the comparison export (§5), not the label file.

Effect on other components: the training loader uses only `confirmed`, non-ambiguous
episodes (`src/data/aa_labels.py`), and the DIP-68 object-event search hides unconfirmed
annotations unless `include_unreviewed=true`. New episodes therefore reach training and
search only after review. Open question: should label files carry a `reviewed_by` field?
That is a schema decision for Aldiyar/Alikhan.

## 4. Comparison screen

Routes: `#/compare` (header link "Compare labels") and `#/compare?job=<id>` (button
"Compare independent labels…" in the annotation screen).

1. With a job, the frame rate comes from the job's tracks and the video is shown; every
   frame number in the table seeks the player. Without a job, the FPS of the original
   recording is typed in. The export records which source was used.
2. Choose label file A and label file B (the JSON exported by the annotation screen). The
   files are only read: nothing is normalized, merged or saved. The screen shows each file's
   SHA-256 and its validation error/warning count.
3. Settings: identity (tracker ID or annotation ID), maximum target gap for pairing
   (default 2 s), tolerance in frames (default 0, see below) and "Compared by".
4. Result: summary, then one row per pair: A | target frames and Δ | B | disagreements, with
   giver contact, receiver contact and completion frames underneath. Disagreeing values
   are highlighted.

The comparison refuses files with different `source_video_id`, and warns when
`session_id` differs or when no ID has the same tracker in both files (files made on
different analysis jobs; switch to annotation-ID identity).

**Tolerance.** The team has not fixed a timestamp tolerance between annotators (annotation
protocol §13, item 2). The default 0 reports every difference; the value used is saved in
the export.

### Matching rules

1. Identity of objects and people: by default the tracker ID from each file's `track_ids`
   (`track:5`), so different ID names bound to the same track match; optionally the
   annotation ID string (`id:backpack_01`).
2. Only episodes about the same object can pair.
3. Target time: pickup → `contact_time`; handover → **`receiver_contact_time`** (receiver
   first contact, event-definitions §7). No-event has no target.
4. Candidate cost: both timed → |target A − target B| in seconds (not paired above the
   maximum gap); both untimed → 0; one timed and one untimed (e.g. pickup vs no_event) →
   paired only after every timed candidate.
5. Greedy in a fixed order: lower cost, then more shared participants, then file order.
   Unpaired episodes are reported as `only_a` / `only_b`.

### Compared fields

`action`, `outcome`, `annotation_status`, `visibility`, `object_category`, participants
(by identity), for handovers with the same action `giver` and `receiver`; times as frames:
`frame = round(time_s * fps)`, differences **B − A** (positive: B marked later).
`target_time` is reported when |Δ target| > tolerance. `contact_time`,
`receiver_contact_time` and `completion_time` are reported when |Δ| > tolerance or one
side lacks the time; when the actions differ only `action` and `target_time` are used,
because the time fields then mean different moments.

## 5. Export format `motionscope-label-comparison-v1` (for Aldiyar / DIP-67)

"Export JSON" → `<source_video_id>.comparison.json`; "Export CSV" →
`<source_video_id>.comparison.csv`. Example generated by the code from the synthetic label
fixture and an edited copy (not real data):
[label-comparison.example.json](label-comparison.example.json).

### JSON

| Field | Meaning |
|---|---|
| `format` | `"motionscope-label-comparison-v1"` |
| `created_at` | ISO 8601 UTC time of the export |
| `reviewer` | "Compared by" as typed; `null` if empty. Not an authenticated identity |
| `source_video_id` | Recording of both files |
| `labels.a`, `labels.b` | `file_name`, `sha256` (of the exact file bytes), `source_video_id`, `session_id`, `annotations` (count), `validation_errors`, `validation_warnings` |
| `settings` | `fps`, `fps_source` (`job_tracks` \| `manual`), `job_id` (or `null`), `identity` (`tracker` \| `annotation_id`), `max_pair_gap_s`, `tolerance_frames`, `frame_rule`, `handover_target` (`receiver_contact_time`) |
| `summary` | `episodes_a`, `episodes_b`, `matched`, `only_a`, `only_b`, `action_disagreements`, `outcome_disagreements`, `agreed_pairs` (matched without any disagreement), `full_agreement` (all matched and all agree), `target`, `target_pickup`, `target_handover` |
| `summary.target*` | `count` (pairs with both target times; per action only when both sides have that action), `within_tolerance`, `mean_abs_frames`, `median_abs_frames`, `max_abs_frames` (`null` when `count` is 0) |
| `warnings` | Texts shown on screen (session mismatch, tracker identity) |
| `pairs` | One record per pair, same fields as a CSV row |

### Pair record / CSV row

One CSV header row, one row per pair, comma-separated, CRLF, RFC 4180 quoting; text that
starts with `= + - @` is prefixed with `'` (as in the alert export). Empty cell = `null`.

| Column | Meaning |
|---|---|
| `pair` | 1-based row number |
| `status` | `matched`, `only_a`, `only_b` |
| `object_key` | `track:<id>` or `id:<object_id>` |
| `a_episode`, `b_episode` | 1-based position in the file's `annotations` (#N in the annotation screen) |
| `a_/b_action`, `a_/b_outcome`, `a_/b_annotation_status`, `a_/b_visibility` | Copied from the label files |
| `a_/b_object_id`, `a_/b_participant_ids` (`;`-separated), `a_/b_giver_id`, `a_/b_receiver_id` | Copied from the label files |
| `a_/b_target_field` | `contact_time` (pickup), `receiver_contact_time` (handover) or empty |
| `a_/b_target_time_s` | Target time in seconds as stored |
| `a_/b_target_frame`, `target_diff_frames` | Target frame of each side and B − A |
| `a_/b_contact_frame`, `contact_diff_frames` | `contact_time` (handover: giver) |
| `a_/b_receiver_contact_frame`, `receiver_contact_diff_frames` | `receiver_contact_time` |
| `a_/b_completion_frame`, `completion_diff_frames` | `completion_time` |
| `disagreements` | `;`-separated: `action`, `outcome`, `annotation_status`, `visibility`, `object_category`, `participants`, `giver`, `receiver`, `target_time`, `contact_time`, `receiver_contact_time`, `completion_time` |

The CSV holds only pairs; reviewer, file hashes and settings are in the JSON.

## 6. Manual check of frame identity (to be done with the backend)

1. Make a clip with burned-in frame numbers, e.g.
   `ffmpeg -f lavfi -i testsrc2=size=640x360:rate=30 -t 10 -vf "drawtext=text='%{frame_num}':fontsize=64:fontcolor=white:x=20:y=20" -c:v libx264 -pix_fmt yuv420p frames30.mp4`
   and the same as `.mkv` (millisecond timebase).
2. Run each through the backend, open the annotation screen, step with `→`/`←` and check
   that the burned-in number equals "Frame N" for several frames, after a seek with the
   timeline and after "Go to".
3. Mark a time on frame N, export, and confirm the file holds `N / fps` rounded to 1 ms.

## Code

| Path | Purpose |
|---|---|
| `frontend/src/components/overlayGeometry.ts` | Presented frame from media time (fix) |
| `frontend/src/api/aa/validation.ts` | Track-at-marked-frame warning; review status notes rule |
| `frontend/src/components/aa/EpisodeEditor.tsx`, `AnnotationScreen.tsx` | Bound tracker labels, `review_required` default, link to comparison |
| `frontend/src/api/aa/labelComparison.ts` | Matching, frame differences, summary, JSON/CSV export, SHA-256 |
| `frontend/src/components/aa/LabelComparisonScreen.tsx` | Comparison screen |

Verification: [DIP-76 verification](../evidence/dip-76-verification.md).
