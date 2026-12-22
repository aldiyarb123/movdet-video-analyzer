# MotionScope Project Creation Plan

Action anticipation and video review

Team plan for Aldiyar Bazarbayev, Alikhan Sekenov and Asylkhan Kozhanov11 December 2026

## 1 Purpose and operator problem

We will build and evaluate a local application that helps a small-site owner or security operator find and review person-object interactions in video. The immediate task is to locate a pickup or handover, identify the visible person and object tracks, and inspect the original footage at the correct time. The next priority is reviewed RGB data and a measurable operator task, followed by a real-data model experiment.

Our problem hypothesis is that scanning footage manually takes too long when the operator knows an object but lacks a precise event time. We have not yet verified demand, review-time savings or independently measured action accuracy. Interviews and a comparative review task must establish whether this is a useful problem to solve.

### A concrete first scenario

An operator receives the question, “When was this backpack picked up, and which visible person took it?” The operator chooses one fixed-camera recording, reviews timestamped candidates, opens the relevant clip, and confirms or rejects the interaction. A handover task additionally distinguishes the giver, receiver contact and completed transfer. “Who” means an anonymous track in that recording; it does not identify a real person.

### Initial scope and boundaries

- One stationary RGB camera; laptop, backpack and suitcase; pickup, handover and carefully reviewed negative examples.

- Evidence remains tied to the original video timeline. A forecast or candidate is separate from a manually confirmed event.

- The system does not infer intention, permission, ownership or theft. It does not perform facial recognition, cross-camera identification or automatic intervention.

### The first decision

Choose one pilot setting and one recurring search task after interviewing actual operators. Agree on a worthwhile time saving, acceptable misses and false-alert burden. Ask whether roughly one second of advance notice enables any concrete action. If retrospective review is valuable but early alerts are not actionable, prioritize the review flow accordingly.

## 2 Current evidence and remaining work

The local engineering setup now demonstrates real processing and real trainer execution. It does not supply the missing action dataset or establish product value. Keep these two kinds of progress separate when planning work and presenting the project.

| Area | Verified state | Remaining evidence |
| --- | --- | --- |
| Vision pipeline | YOLO11n and ByteTrack process actual frames; pose and causal interaction features are implemented. | Action coverage, visibility limits and real-scene error analysis. |
| Local orchestration | n8n 2.50.9 on Node.js 24; local owner account created; three workflows imported. | Each teammate reproduces a run and understands the inputs and logs. |
| Diagnostic training | Actual cache, baselines and three-epoch GRU/export completed on synthetic features: 188 train windows and 196 validation windows. | Reviewed RGB recordings and independent model evaluation; fixture scores carry no real accuracy claim. |
| Application analysis | Actual uploaded-video job 29424291faa1 completed through the application workflow. | Reviewed pickup/handover scenarios and a real anticipation artifact. |
| Real training | Workflow exists and is blocked because MOVDET_LAB_DATA_CONFIG is not configured with reviewed real data. | Dataset, review, split acceptance and the local data configuration. |
| Operator benefit | Specific search/reconstruction problem and validation method are defined. | Interviews and timed comparison with the current manual or NVR method. |

### How to interpret the demonstrations

The diagnostic profile uses generated feature sequences and labels. It executes the trainer rather than substituting prepared metrics. Its artifact has purpose=test_fixture and is not installed as an application model. The public Ultralytics bus-pan clip is a separate transport and vision diagnostic; it is not a reviewed pickup/handover dataset.

DIP-62 frontend history, alert details, filters, exports, manual review and clips merged through PR 39. Verification with a real action artifact and user pilot remains pending. The application workflow runs actual detection/tracking with forecasts and alerts disabled by default; its completed video job does not demonstrate action anticipation.

### Where the work lives

DIP-62 merged into main at commit 9b88aa8 on 11 December 2026. The orchestration work is on DIP-46-n8n-training-workflows in PR 40. Record the exact commit and any local changes with each experiment; review and merge status remain separate from real-data validation.

## 3 System design and learning concepts

We borrow Teachable Machine’s understandable Gather, Train, Preview and Export loop. Our implementation remains a causal GRU over video observations; no Teachable Machine classifier or remote training service replaces it. The loop makes data quality, learning and review visible to the team.

```mermaid
flowchart LR
    A[RGB frames] --> B[YOLO11n and ByteTrack]
    B --> C[Pose and causal interaction features]
    C --> D[Past feature windows]
    D --> E[Baselines and causal GRU]
    E --> F[Candidates and evidence]
```

### What each part learns or computes

- The detector produces current-frame boxes. ByteTrack associates detections into local tracks. A detected backpack or persistent ID alone does not establish an interaction.

- The shared extractor produces 149 ordered interaction values with missing-data masks. The cache forms past-only windows. Encoded GRU input has 149 normalized values followed by 149 masks per step.

- The distance and velocity baseline uses wrist approach information. Logistic regression learns from a compact summary. They establish whether the more complex sequence model earns an improvement.

- A unidirectional GRU summarizes ordered past features and scores none, pickup and handover for each horizon. The primary horizon is 1 second; 0.5 and 2 seconds are separate experiments, not promised warning times.

### Training and export in plain terms

An epoch visits the training examples. Loss is the optimization objective. Validation guides early stopping, architecture choice, temperature and thresholds. Lower training loss does not prove performance on unseen recordings. Normalization uses training statistics only and must remain identical in the exported model and runtime.

The artifact includes weights, feature schema, normalization, horizons, labels, thresholds, model version and provenance. A technically valid export still needs independent evaluation and review. Runtime softmax scores have no verified probability interpretation; the interface must not turn them into certainty percentages.

## 4 Establish the problem and record a pilot

### Phase 1 Validate the operator task

Aldiyar coordinates this phase; Alikhan and Asylkhan participate and review the findings. Inputs are the working problem statement and access to people who currently review video. The output is a chosen setting, an evidence-backed task and explicit acceptance criteria for the pilot.

1. Interview a suggested first round of 3–5 relevant operators. Ask about the last real search task, known information at the start, current tools, duration, mistakes and required evidence. Mark self-reported time separately from timed observation.

1. Ask how many irrelevant candidates they could review per hour or shift, which missed interactions matter, and whether an advance alert enables a specific action. Preserve contrary evidence and existing solutions.

1. Write an anonymized findings note. Choose one setting and task; agree on review-time improvement, miss tolerance, false-alert budget and required useful lead time. Values remain pending until the team has evidence.

Acceptance: another member can identify the operator, the concrete task, the current method, the observed cost and the decision that a pilot will resolve. Do not proceed to a large collection campaign solely because the model is interesting.

### Phase 2 Run a small recording and review pilot

Alikhan coordinates coverage; all three record and label examples. Aldiyar checks extraction and Asylkhan checks video review. This phase depends on agreed event definitions and a storage/consent decision. Inputs are a stationary RGB camera, volunteers, target objects and a session ID plan.

1. Record a few 15–30 second clips at 720p/1080p and 25–30 FPS. Keep about 5 seconds before contact and 3 seconds after completion. These are capture targets rather than performance claims.

1. Include pickup, completed handover and hard negatives: reaching or touching without lifting, adjusting an object, offering without transfer, a handshake and walking past. Capture uninterrupted normal activity too.

1. Run the actual extraction helper, inspect same-pass tracks/features and label full recordings. Verify original-clock timing, visible hands/object and acceptable video quality before scaling collection.

Output: private original files and hashes, recording/session IDs, conditions, same-pass feature caches/tracks, reviewed pilot labels, annotation disagreements and measured time spent on recording, extraction and review.

Acceptance: the pilot can pass dataset validation with usable independent train/validation sessions. Two members can explain and resolve example labels without inventing unseen contact. Re-estimate the schedule from the measured collection and review effort.

## 5 Build an accepted dataset and baselines

### Phase 3 Review data and freeze splits

Alikhan owns dataset acceptance. Aldiyar reviews feature compatibility and all members independently annotate a shared sample. Inputs are original recordings, the event protocol and same-pass extractor outputs. This phase depends on the technical pilot; its outputs are reviewed labels, a frozen manifest, a split register and a coverage report.

1. Watch each whole recording. Mark pickup first contact and completion separately. For a confirmed handover, receiver first contact is the forecast target and transfer completion is distinct. Record giver contact if visible; never invent an unseen moment at frame zero.

1. Map stable annotation person/object IDs to tracker IDs from the same extraction pass. Keep retrospective corrections and giver/receiver ground truth in labels, never in causal input features. Set reviewed=true only after the full recording and mapping are checked.

1. Keep cancelled actions as negatives and ambiguous or occluded evidence explicit. Review disagreements in class, role, identity and time; record the accepted tolerance and corrections.

1. Assign whole sessions, original recordings, adjacent clips, duplicates and agreed participant groups before generating windows. Check the private participant register for aliases. The code can reject a session crossing splits; it cannot detect the same person under another name.

1. Keep the test set reserved. Define how continuous normal footage is divided for development and independent evaluation. Fit normalization only on masked training values; preserve those statistics for validation, test and runtime.

Coverage plan: the existing guide proposes an initial 100–150 reviewed episodes before a larger target of 300 pickups, 300 handovers, 600 negatives, 8–12 volunteers and 8–12 hours of normal footage. These are unachieved collection targets. Revise them openly if the pilot shows infeasible effort or missing variation.

Acceptance: explicit review flags, compatible complete RGB caches, independent train/validation sessions, confirmed positives in both development splits and documented class/visibility coverage. A passing JSON check does not certify label correctness or adequate sample size.

### Build windows and establish the baseline

Run validate_dataset, build_cache and benchmark through n8n. Review source annotation counts separately from window counts; cancelled and ambiguous attributes can overlap. Inspect meta.json and stats.json, missingness, class balance and source split identity. Compare distance_velocity and logistic_regression under the same event matching, grouping, horizons and false-alert budget used for the GRU.

Output and review: preserve the cache identity, train-only normalization, baseline configurations, validation reports and failure examples. A second member reproduces them. If data is blocked or counts are implausible, correct the source problem before training.

## 6 Train the GRU and evaluate independently

### Phase 4 Train and select on development data

Alikhan owns training; Aldiyar reviews artifact compatibility and a second member reproduces the run. Inputs are the accepted cache, baseline results and fixed development configuration. The phase depends on reviewed data and validated splits. The output is an immutable candidate artifact with curves, validation comparison and known failures.

1. Record dataset/cache fingerprints, feature schema, seed, software versions and Git state. Run train_gru through the fixed bridge stage. The real profile currently searches hidden sizes 64/32 with one layer and up to 40 epochs with early stopping; change experiment settings through a reviewed configuration change.

1. Inspect train/validation loss curves, per-action event results, hard negatives, visibility and tracking failures. Select architecture, temperature and alert thresholds using validation only. A low loss or an attractive synthetic score is insufficient.

1. Compare GRU and both baselines at the same false-alert budget. The current lab configuration uses 2 alerts/hour as a development value; interviews must determine whether that burden is acceptable for the pilot setting.

1. Run inspect_results to check purpose and weights SHA-256 and review curves, baseline results, GRU validation results and comparison at the budget. Record why the selected candidate is worth an independent test, even if it does not beat the baseline.

Acceptance: a second member can reproduce the command and identify inputs, operating point, model version and limitations. The artifact is loadable with the shared schema and train-only normalization. No held-out test result has influenced selection.

### Phase 5 Freeze and test independently

Alikhan runs the existing DIP-63 evaluation after the team freezes the GRU, baseline parameters, thresholds, matching rules and evaluation protocol. Another member reviews and reproduces the report. This phase is separate from the n8n learning loop.

Evaluate unseen test recordings and separately identified normal footage. Report event precision, recall and false alerts/hour by action and horizon, video lead time, effective lead time after measured end-to-end latency, visibility/ID-switch failures and unsupported conditions. Report latency as not measured if evidence is missing.

Check disjoint sessions and test sources, train-only normalization, the same extractor and data version, and causality: changing future observations must not change earlier features or forecasts. Preserve one-to-one event matching and alert deduplication for every model. Reruns require a recorded reason; never silently retune on the test set.

Acceptance: integrity checks pass; counts and denominators accompany metrics; failures and uncertainty are retained; the frozen report supports a specific accept, collect-more-data or change-model decision. Current cache metrics exclude windows inside an already started action, so they do not alone establish full continuous-alert coverage.

## 7 Integrate the model and complete the application

### Phase 6 Install a reviewed model deliberately

Aldiyar owns model integration. Alikhan reviews the artifact and Asylkhan checks the displayed behavior. Inputs are the immutable real-data artifact, independent report and accepted operating point. This phase depends on the model review decision; the n8n training workflow never installs weights automatically.

1. Verify model purpose, manifest, weights SHA-256, feature order, horizons, labels, thresholds, preprocessing and train-fitted normalization. Choose a new model version instead of overwriting an existing artifact.

1. Exercise the same model through file and camera paths. Check original timestamps, warm-up history, missing pose, occlusion, ID switches, frame gaps and camera loss. Distinguish no event from insufficient data and unavailable model.

1. Measure end-to-end latency, including capture/decode, detection, pose/features, inference, transport and display. Match every shown forecast to its issue time, source frame and model version.

Acceptance: file/camera evidence matches the documented contract; unsupported conditions are visible; installation and rollback steps are recorded; a diagnostic artifact cannot enter the normal production model path.

### Verify merged history and review with DIP 62

DIP-62 history and review implementation is merged. Asylkhan now owns integration verification with a real artifact and pilot, with Aldiyar reviewing API use and Alikhan reviewing event semantics. Use actual jobs, tracks, forecasts and persistent history; preserve the immutable first forecast separately from manual confirmation.

- Let the operator open the source video or available evidence clip at the candidate time, inspect person/object tracks and review the action. Handle explicit clip states, empty history, pagination, filters and exports.

- Keep video overlays aligned through seeking, pausing, scaling and letterboxing. Respect original dimensions, frame IDs and source time rather than browser playback guesses.

- Show the actual model ID, missing model, insufficient history, poor visibility, network errors and cancellation. Do not fabricate forecasts or convert unverified softmax scores into certainty percentages.

- Keep technical training logs in the team process view; the operator interface should expose information that helps review a video interaction.

### Validate the user task after integration

Run the agreed review question with actual operators on reviewed footage. Compare the existing manual/NVR method with the assisted flow, using different comparable recordings and counterbalanced tool order. Measure time to a correct evidence-backed answer, misses, wrong participant/object associations and irrelevant candidates reviewed. Record unsuccessful tasks rather than omitting them.

Acceptance: the complete flow is usable from source selection to evidence review and confirmation, and the measured task comparison supports the stated benefit. If anticipation helps less than simple search or bookmarking, retain that result and adjust the product scope.

## 8 Responsibilities and proposed sequence

The critical path is operator research, reviewed RGB data, train/validation selection, independent testing, model integration with the merged DIP-62 history flow, and defense evidence. Infrastructure and interface verification proceed in parallel.

| Member | Accountable work | Next reviewable handoff |
| --- | --- | --- |
| Aldiyar | Problem validation; detector/tracker/features; bridge/n8n; backend and model integration. | Operator findings; reliable extraction; visible run evidence; artifact compatibility and file/camera checks. |
| Alikhan | Data/review/splits; cache and baselines; GRU; independent evaluation. | Accepted manifest and coverage; reproducible comparison; immutable artifact/report; frozen independent results. |
| Asylkhan | Results and annotation UI; forecasts; verify merged DIP-62; user-task comparison. | Evidence-aligned review flow, truthful statuses and errors, timed manual-versus-assisted task results. |

### What we do now

Aldiyar arranges discovery interviews and verifies that another member can start the local lab. Alikhan audits whether any usable real recordings exist, prepares the private register/coverage sheet and organizes a shared annotation sample. Asylkhan checks the current real-data screens and writes the exact search/review task. All three record the small technical pilot and review representative labels.

### What follows the pilot

Alikhan scales collection after extraction/review works, freezes splits and runs the cache/baseline comparison. Aldiyar resolves extractor or contract failures and preserves stage evidence. Asylkhan verifies the merged history/review flow against actual schemas and later the real artifact. After selecting a candidate model, freeze the independent protocol, test, then integrate and measure user benefit.

| Relative period | Proposed focus | Exit condition |
| --- | --- | --- |
| Week 1 | Interviews; small recording/review pilot; teammate reproduction. | Chosen task and criteria; usable reviewed pilot; measured effort. |
| Week 2 | Broaden data coverage; freeze splits; build cache and baselines. | Accepted data and reproducible baseline report. |
| Week 3 | GRU validation experiments and error review; verify merged UI in parallel. | Frozen candidate, parameters and evaluation protocol. |
| Week 4 | Independent evaluation; reviewed integration; user tasks and defense. | Evidence-backed accept/change decision and reproducible demonstration. |

The four weeks are uncommitted estimates; the larger collection targets may take longer. Re-estimate after the timed pilot. No deadline has been supplied. We use 40 percent as an internal planning target pending the forthcoming requirements file; it is not an institutional completion assessment.

## 9 Operate and understand the local n8n lab

Use the project Python environment and the n8n setup guide in the repository. The installed services bind to localhost: n8n on port 5678 and the training bridge on 8770. The local owner account is already created. Keep credentials and local n8n state private; no model-provider API key is required.

### Run the learning loop

1. Start the managed services with python n8n/manage.py start-all and inspect python n8n/manage.py status. Open http://localhost:5678 and choose Diagnostic training or Real training.

1. Click Execute workflow. Open each executed node and inspect its input/output JSON. Follow validate_dataset, build_cache, benchmark, train_gru and inspect_results. The displayed bridge run ID connects the graph to the persistent evidence.

1. For a diagnostic, confirm profile=diagnostic and purpose=test_fixture. Inspect actual commands, attempts, timestamps, exit codes, log tails, output paths and SHA-256 hashes. The final record must remain diagnostic_complete with production_ready=false.

1. For a real cycle, prepare the reviewed dataset first. Set MOVDET_LAB_DATA_CONFIG to its existing local real_rgb JSON configuration, restart the managed services and create a new run. Read real.ready and real.reason from GET /api/lab/status.

1. Review a completed real run as awaiting_review. Open Read training run summary for curves, metrics, baselines and artifact purpose. Open Read audit journal for the recorded event sequence and integrity result. Choose the next action with a human reviewer.

### What the workflow nodes mean

Manual Trigger starts the run. Edit Fields stores the intended configuration. HTTP Request calls the fixed bridge API; Wait and If poll until a stage completes. Stop And Error preserves an actionable failure. Sticky Notes explain the process. The application workflow additionally reads the allowed local file, uploads it to the actual backend and polls the resulting job before reading tracks and scoped history.

The bridge performs the Python work one stage at a time. A stage POST has an empty body; it cannot submit arbitrary commands. Repeating a queued, running or completed stage request is idempotent. The next stage requires completed prerequisites. Failed or interrupted attempts retry into a new directory rather than overwriting evidence.

### Handle blocked and failed work

Pending, queued, running, completed, blocked, failed, cancelled and interrupted have different meanings. Read the reason and logs. The current real workflow is correctly blocked on missing real-data configuration. Do not change a fixture’s provenance to make it pass. An editor connection error usually calls for checking the service status and configured ports.

n8n polling stops after 15 minutes per stage; the bridge’s default subprocess budget is one hour. A polling timeout does not cancel the computation. Inspect the bridge run, then explicitly cancel it if necessary. Raise both limits deliberately for a justified longer experiment. A restart preserves completed runs and marks unfinished attempts interrupted.

## 10 Measurement and acceptance criteria

Agree on practical thresholds with operators after the pilot, then freeze the model operating point on validation. Until that happens, targets are pending. Keep configured experimental values separate from user-grounded requirements. Report event counts, footage hours and task sample sizes alongside rates.

| Measure | How to calculate or observe it | Decision it supports |
| --- | --- | --- |
| Review task time | Time from the search question to a correct evidence-backed answer; retain failed tasks. | Does the assisted flow save a worthwhile amount of time versus manual/NVR review? |
| Event precision and recall | Matched alert groups / issued groups; matched confirmed events / relevant confirmed events. Break down by action and horizon. | Are candidates useful, and how often are interactions missed? |
| Wrong reconstruction | Incorrect event class, person/object association or timestamp outside the agreed tolerance. | Does the answer remain correct when the flow is faster? |
| False alerts per hour | Unmatched alert groups divided by reviewed normal-footage hours, using fixed matching and deduplication. | Can the operator tolerate the review burden? |
| Useful lead time | Target source-video time minus observation source-video time, minus measured end-to-end capture/processing/display latency. | Can a forecast arrive early enough for a concrete action? |
| Coverage and failures | Counts by source/session/participant groups, object, lighting, visibility, speed and negative type. | Which conditions support the claim and which require more data? |

### Keep model comparison fair

Use one clock consistently. If target and delivered alert already have comparable wall-clock timestamps, useful lead time is target wall time minus alert-delivery wall time; do not subtract latency again. Clock alignment has not been established by this setup. Report missing measurements explicitly.

Use the same features, splits, definitions, matching, grouping and latency treatment for each model. Compare recall at the same false-alert budget as well as precision/F1. A configured 1 second horizon is not measured lead time. Report the actual distribution and late or missed events.

Pickup target time is first contact during a confirmed completed pickup. Handover target time is the receiver’s first contact during a completed transfer. Contact without completion belongs to the cancelled/no-event handling. A group may match at most one event, and each event is counted once. Ambiguous evidence remains explicit.

### Validate the operator benefit separately

Prepare comparable unseen recordings and ground-truth answers. Counterbalance whether participants use the current method or MotionScope first, and avoid giving both methods the same remembered clip. Measure search time, answer correctness, misses and candidate review burden. Ask which evidence was missing. A small pilot gives directional evidence; state its sample and limits rather than treating it as a market result.

## 11 Risks and reproducible evidence

| Risk | Observable sign | Action and owner |
| --- | --- | --- |
| No repeated operator need | Interviews reveal rare tasks, adequate existing tools or no action possible on short alerts. | Aldiyar narrows the task or reconsiders the early-alert feature; retain contrary findings. |
| Unreviewed or weak data | Pending templates, few sessions, unclear contact or missing negatives. | Alikhan blocks training acceptance, reviews labels and collects the missing conditions. |
| Leakage or identity errors | Related clips cross splits; aliases or future-corrected IDs enter inputs. | Alikhan audits the register; Aldiyar checks causality and extractor use; rebuild affected results. |
| Model adds little value | GRU fails to beat baselines at the fixed budget or useful lead time disappears after latency. | Alikhan reports the result; team revises data/features/task rather than hiding the baseline. |
| Misleading interface | A score appears as certainty, a track as identity, or missing data as no event. | Asylkhan renders actual contract states and aligns evidence with source time. |
| Runtime or long-job failure | Service unavailable, interrupted attempt or polling timeout while Python continues. | Aldiyar checks managed processes/logs, preserves attempts, cancels or retries deliberately. |

### Preserve enough evidence to reproduce a decision

Preserve Git state, Python/dependency versions, dataset/split identities, schema/configuration, cache hash, seed, operating points, model version and weights checksum. Save n8n execution and bridge run references together. Each attempt retains its command, log, times, exit code and output hashes. Source IDs replace identifiable paths in shared reports.

### Record and verify every step

For each new run, retain an append-only journal of creation, block, queue, start, completion/failure, cancellation, restart and retry events. Entries record sequence, UTC time, stage/attempt/status, reported initiator and workflow/execution context, metadata, previous hash and event hash. Initial evidence includes Git, Python/dependency versions; later evidence links input fingerprints, commands and output checksums.

Read GET /api/lab/runs/{id}/journal or the final Read audit journal node. Require verified=true and inspect validation_reason. Legacy runs without a journal remain legacy_unverified; do not reconstruct invented past events. Local hash-chain verification detects sequence/content inconsistencies under its checks. It does not authenticate the initiator, prevent rewriting the whole local store or prove real model accuracy.

Record manual work too: interview notes, recording/label reviews, disagreements, accepted splits, experiment decisions, reviewer, date, evidence reference and next owner. Keep raw videos, private registers, credentials and weights outside Git. Use individual accounts, actual issue references and another member’s PR review before merge. Never invent measurements or completed criteria.

## 12 Completion and defense plan

### Definition of done for the first credible release

- The team has a specific operator, setting and repeated search task supported by actual discovery evidence, plus agreed measurable pilot criteria.

- Reviewed RGB data has traceable originals, resolved label examples, documented coverage, independent splits, hard negatives and identified normal footage.

- The cache and baselines are reproducible. The GRU candidate has train/validation curves, a fair baseline comparison, immutable provenance and no test-driven tuning.

- A frozen independent report states precision/recall, false alerts/hour, useful lead time with latency, causality/integrity checks and supported conditions. If acceptance fails, the report records the change decision.

- A reviewed real artifact works through file/camera inference. The operator can find, inspect and confirm evidence through the actual history/review flow, including DIP-62 behavior and honest unavailable/error states.

- Timed manual/NVR-versus-assisted tasks measure correctness and burden as well as speed. Another member can reproduce the demonstration; each new run has a verified journal and manual decisions have review records.

### A truthful defense demonstration

1. State the operator question and what interviews or tasks have actually established. Distinguish remaining hypotheses.

1. Explain the frames, detector/tracker, pose/features, causal windows, baseline and GRU in order. Show why future evidence cannot enter an earlier forecast.

1. Open the n8n execution and corresponding run record. Identify its profile and purpose before showing any curves. A fixture run establishes trainer wiring only.

1. Show original video evidence, a real failure or unsupported condition, and the independent comparison if completed. State absent measurements plainly.

1. Finish with the measured decision and next work: accepted conditions, remaining data or changes. Do not claim intention inference, guaranteed prevention or world-first novelty.

### Working references

Repository documents provide the detailed commands and contracts. The online links below are public project or official reference pages; local links work only while the services are running.

[MotionScope repository](https://github.com/aldiyarb123/movdet-video-analyzer)

[Local n8n editor   http://localhost:5678](http://localhost:5678)

[Local training API   http://127.0.0.1:8770/docs](http://127.0.0.1:8770/docs)

[n8n official npm installation and versioned local runtime](https://docs.n8n.io/hosting/installation/npm/)

[n8n official CLI import and execution commands](https://docs.n8n.io/hosting/cli-commands/)

[Google Teachable Machine learning loop](https://teachablemachine.withgoogle.com/)

Repository reading order: n8n/README.md; docs/orchestration/problem-validation.md; docs/orchestration/team-playbook.md; docs/orchestration/evidence-template.md; docs/action-anticipation/recording-to-training.md; DIP-53, DIP-54, DIP-57, DIP-58, DIP-60 and DIP-63 guides.
