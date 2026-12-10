# Action anticipation: team workflow and first tasks

Milestone: [DIP-46](https://movdet-video-analyzer.youtrack.cloud/issue/DIP-46).
Repository: <https://github.com/aldiyarb123/movdet-video-analyzer>.

All project deliverables, YouTrack issue content, documentation, code comments,
commit messages and PR descriptions are written in English. Discussion in chat
may use Russian.

## How the parts fit together

The goal is to anticipate object pickup or handover from past video frames.
Initial objects are laptops, backpacks and suitcases. The primary experimental
horizon is 1 s; actual quality is determined by independent evaluation.

```text
Aldiyar: frames -> YOLO/tracker -> current observations -> pose/interaction features
Alikhan: definitions -> annotated recordings -> past-only windows -> baseline/GRU -> evaluation
Asylkhan: upload/camera -> real results -> annotation -> forecasts -> history/clips
```

The first shared agreement is the data contract. The proposed observation format
is described in [DIP-49](dip-49.md); Alikhan reviews it in DIP-47. Agree on field
names, time units and coordinates before integrating parallel work.

The DIP-52 implementation adds a [versioned pose/interaction feature contract](dip-52.md)
for DIP-53 training caches and DIP-58 inference. It uses 149 ordered values with
missing-data masks; both paths share the same causal extractor.

The [DIP-56 camera worker](dip-56.md) supplies live webcam/RTSP frames and the same
observations/features over an ACK-paced WebSocket. For DIP-59, Asylkhan should read
its frame/overlay contract and render/acknowledge one complete message at a time.

[DIP-60](dip-60.md) adds the persistent alerts/history/evidence contract for the
forecast and history screens. Opt in with `settings.alerts.enabled=true` only
alongside anticipation; recording defaults off. Read `/api/alerts`, retain the
immutable first forecast, handle explicit clip states and keep manual event
confirmation separate. Use page cursors with unchanged filters for history and
JSON/CSV exports. The current local API requires no external API/Bearer token.

[DIP-58](dip-58.md) adds the shared file/camera GRU runtime and a proposed strict
artifact/export contract. Alikhan should review `gru_model.py` and the artifact
schema before exporting his trained model. Asylkhan should use the documented
forecast states, original frame/time and model IDs, without inventing percentages
or predictions when the model is unavailable. Trained weights are not supplied yet.

The cache/protocol/training implementations are now merged (PRs #26–#28).
The [recording-to-training guide](recording-to-training.md) explains the next
shared dependency: reviewed RGB recordings, followed by training and independent
evaluation. Use the [runtime forecast schema](../schemas/action-anticipation/runtime-forecast.schema.json)
for actual backend output; the initial request-oriented proposal has different clocks and IDs.

For handover, the anticipation target is the receiver's first contact during a
confirmed transfer. Completion is a separate annotation. Contact without a transfer
is incomplete. Giver/receiver roles are ground truth, not feature inputs.

## First task for each member

| Member | First issue | Concrete outcome |
|---|---|---|
| Aldiyar | [DIP-49](https://movdet-video-analyzer.youtrack.cloud/issue/DIP-49) | Current-frame observations before the motion filter, causality tests, compatible reports/API |
| Alikhan | [DIP-47](https://movdet-video-analyzer.youtrack.cloud/issue/DIP-47) | Event definitions, annotation examples, observation/forecast schemas and split/evaluation rules |
| Asylkhan | [DIP-48](https://movdet-video-analyzer.youtrack.cloud/issue/DIP-48) | ResultsViewer shows actual job video/tracks, progress, statuses and errors |

### Aldiyar: DIP-49

The implementation is prepared in `DIP-49-causal-frame-processing`. Read
`VideoFrames`, `YoloFrameProcessor.process`, `TrackAccumulator.consume` and
`on_observation`. Run the [documented commands](dip-49.md) and explain why a final
`moving` label must not become a prediction feature. Merge after review.
Next: DIP-52, current-frame pose and interaction features.

### Alikhan: DIP-47

1. Branch `DIP-47-event-protocol` from the latest `main`.
2. Prepare `docs/action-anticipation/event-protocol.md` and JSON examples under
   `docs/action-anticipation/examples/`.
3. Define pickup/handover, first contact, completion, giver and receiver, cancelled
   actions, occluded hands, disappearing objects and ambiguous cases.
4. Define annotation fields for source video, session, participants, object,
   action, contact/completion time and visibility. Include at least one concrete
   example each of pickup, handover, a negative episode and ambiguity.
5. Review the proposed DIP-49 observation contract. Define the separate forecast
   schema with `action`, `horizon_s`, `score`, issue time and model version.
6. Split original recordings by sessions/people into train/validation/test before
   generating windows. Tune parameters on validation. Evaluate event clips and
   continuous normal footage separately, including false alerts per hour.
7. All three members annotate a shared sample and resolve disagreements. Record
   decisions and submit the document for PR review.

DIP-47 requires precise schemas and reviewed examples. GRU training belongs to
DIP-57 after the data/windows are prepared. Recording and checking annotations
are shared team work; Alikhan organizes consistency and coverage.

### Asylkhan: DIP-48

1. Branch `DIP-48-real-results-viewer` from the latest `main`.
2. Read `frontend/src/App.tsx`, `frontend/src/api/jobs.ts`,
   `frontend/src/components/ResultsViewer.tsx` and `docs/api/README.md`.
3. Save the `id` returned by `POST /api/jobs` and pass it into `ResultsViewer`.
4. Read status through `GET /api/jobs/{id}` or SSE `/events`. Handle `queued`,
   `running`, `done`, `failed` and `cancelled`. Progress is a number from 0 to 1.
5. After `done`, load `/api/jobs/{id}/video` and `/api/jobs/{id}/tracks`.
   Remove `createDemoTracks` from the working path. Any retained demo must be an
   explicitly selected demonstration mode.
6. API boxes are `[frame, x, y, width, height]` in original-frame coordinates.
   Use `fps`, `width`, `height`, scaling and `object-fit: contain` letterboxing.
   Do not confuse these with internal DIP-49 `box_xyxy`. Seeking and pausing must
   preserve the correct overlay frame.
7. Verify `POST /cancel`, API/network errors, empty results, reloading with a
   saved `job_id`, and reopening an older result.
8. Attach reproduction steps and screenshots of real processing to the PR.

The DIP-48 API already exists, so this task can start alongside DIP-49. `/tracks`
keeps its format. Real processing requires `MOVDET_PROCESSOR=pipeline`; `stub`
intentionally returns empty tracks. The annotation screen follows in DIP-50.

## Remaining work sequence

| Owner | Sequence |
|---|---|
| Aldiyar | DIP-49 frames -> DIP-52 features -> DIP-56 camera -> DIP-58 inference -> DIP-60 alerts/history API -> DIP-64 release |
| Alikhan | DIP-47 protocol -> DIP-51 data -> DIP-53 windows/cache -> DIP-54 baseline -> DIP-57 GRU -> DIP-63 independent evaluation |
| Asylkhan | DIP-48 real results -> DIP-50 annotation -> DIP-55 settings -> DIP-59 live view -> DIP-61 forecasts -> DIP-62 history/UX |

Actual dependencies are linked in YouTrack. Work can proceed iteratively: the
first 100–150 annotated episodes are needed before the full dataset is ready.
Training-window preparation and camera inference must use the same extractor.

## Shared rules

- One issue per branch, commits prefixed with its DIP ID, and a PR reviewed by
  another team member before merge. Each member uses their own account;
  see `CONTRIBUTING.md`.
- PRs describe behavior, reproduction steps, results and limitations. Close an
  issue only after checking all Acceptance Criteria.
- Keep videos of people, model weights and `.env` out of Git. Commit schemas,
  code, configurations and anonymized examples; record data sources and versions.
- Do not invent training results, interviews or tests. Do not display `score` as
  a probability percentage until its calibration is verified.
- Prediction inputs exclude future frames, final `moving`, the full track's end
  frame and IDs corrected retrospectively from annotations.
- No event and insufficient data are distinct states.

## Starter prompt for Alikhan's AI assistant

```text
We are building the MotionScope diploma project as a team of three. Repository:
https://github.com/aldiyarb123/movdet-video-analyzer
YouTrack milestone: DIP-46. My first task is DIP-47: event definitions, annotation
protocol and data contracts. I own data, the baseline, GRU training and evaluation.

Read CONTRIBUTING.md, docs/action-anticipation/team-start.md,
docs/action-anticipation/dip-49.md and the actual source code. If DIP-49 is not
merged into main, inspect DIP-49-causal-frame-processing or request its patch/PR.
Do not assume another branch has already been merged.

We anticipate pickup of a laptop/backpack/suitcase and handover to another person
from previous frames of one stationary camera. The primary horizon is 1 s;
0.5/2 s are separate experiments. The stack is YOLO + ByteTrack, pose/interaction
features and a small GRU. Prevent future leakage; split original sessions/people
before generating windows.

Help implement DIP-47: event/timestamp definitions, ambiguous-case rules, JSON
examples, observation/forecast schemas, split and evaluation protocols. Verify
agreements with backend/frontend. Do not invent agreement, metrics or data.
Start from current main, create DIP-47-event-protocol, prepare concrete files and
explain the decisions for my defense. Write all project artifacts in English.
Follow the repository workflow: another member reviews the PR before merge.
```

## Starter prompt for Asylkhan's AI assistant

```text
We are building the MotionScope diploma project as a team of three. Repository:
https://github.com/aldiyarb123/movdet-video-analyzer
YouTrack milestone: DIP-46. I own the frontend. My first task is DIP-48: connect
ResultsViewer to real jobs, video and tracks instead of createDemoTracks.

Read CONTRIBUTING.md, docs/action-anticipation/team-start.md,
docs/api/README.md, frontend/src/App.tsx, frontend/src/api/jobs.ts,
frontend/src/components/ResultsViewer.tsx and src/backend/app.py/schemas.py.
If the DIP-49 document is not in main, request the PR/patch. Do not assume it has
already been merged. Branch DIP-48-real-results-viewer from current main.

Pass job_id into ResultsViewer, connect actual statuses through GET or SSE and
load /video and /tracks after done. API boxes are [frame,x,y,width,height]; account
for fps, source dimensions and scaling. Handle queued/running/done/failed/
cancelled, cancellation, network errors, empty results and page reloads.
Use MOVDET_PROCESSOR=pipeline; stub returns empty tracks.

Later tasks add annotation, settings, live frames, forecasts and history. The
future model predicts pickup/handover; do not simulate its output in this task.
Help implement DIP-48 in the existing project style, check the build and a real
API workflow, prepare a defense explanation and submit a PR for another member's
review. Write issue content, documentation, code comments and PR text in English.
```
