# Team playbook: from a recording to a reviewable model

Read the [problem statement](problem-validation.md) first. This playbook turns
the team's existing action-anticipation code into shared, observable work. It
does not report a trained real-data model, verified demand or completed user
interviews. All deliverables and prompts below are in English.

DIP-62 alert history, details, filters, exports, manual review and clips are now
merged through PR 39 at main commit `9b88aa8`. Asylkhan's next handoff is
integration verification with the real artifact and user pilot, rather than
reimplementing that frontend. Actual model and user-quality acceptance remains
pending. The team's 40 percent figure is an internal planning target awaiting
the forthcoming requirements file, not an institutional completion assessment.

## Ownership and handoffs

| Work | Accountable owner | Input | Reviewable output | Next reviewer |
|---|---|---|---|---|
| Problem interviews and success criteria | Aldiyar, with all members | Current operator workflow | Anonymized evidence and measurable pilot decision | Alikhan and Asylkhan |
| Recordings and consent/storage decisions | All; Alikhan coordinates coverage | Event protocol and recording plan | Original videos, session register, manifest, provenance | Another member |
| Labels, split register and dataset acceptance | Alikhan | Videos and same-pass tracks | Reviewed label files, ambiguity log, frozen session/participant split plan | Aldiyar plus shared sample by all |
| Detector/tracker/pose and causal extractor | Aldiyar | Original frames and shared feature contract | Versioned observations/features and extraction diagnostics | Alikhan |
| Cache, baselines, GRU and final evaluation | Alikhan | Reviewed data, fixed extractor and splits | Cache/report, baseline comparison, immutable artifact and later independent report | Aldiyar; second member reproduces |
| n8n and local bridge | Aldiyar | Existing fixed Python stages | Visible local runs with commands, logs, reasons and output hashes | Alikhan runs diagnostic, Asylkhan reviews usability |
| Frontend annotation/results/history | Asylkhan | Actual backend schemas and run/forecast states | Video-aligned overlays, honest states and navigable evidence | Aldiyar and a task participant |
| Artifact integration | Aldiyar | Reviewed artifact and report | File/camera compatibility evidence and explicit model version | Alikhan |
| Product task comparison | All; Asylkhan coordinates usability | Working review flow and reviewed footage | Timed comparison with the current manual/NVR method | Team reviews contrary evidence too |

Accountability means one person keeps the handoff complete; it does not mean
that only that person records videos, labels examples or reviews results. Each
member commits their own work using their own account. Follow
[CONTRIBUTING.md](../../CONTRIBUTING.md): actual issue, branch, focused commits,
review by another member and then merge. The work packages below are proposals;
they do not create YouTrack issues or invent task IDs.

## The understandable learning loop

We borrow the *Gather → Train → Preview/Export* learning pattern from
[Google Teachable Machine](https://teachablemachine.withgoogle.com/). We use the
pattern to make inputs, training and review understandable. Our implementation
remains the repository's causal sequence model.

```mermaid
flowchart LR
    G["Gather: record, label, review, split"] --> V["Validate dataset"]
    V --> C["Build causal feature windows"]
    C --> B["Measure simple baselines"]
    B --> T["Train and select GRU on train/validation"]
    T --> P["Preview reports and inspect export"]
    P --> R["Human review: errors, coverage and artifact"]
    R -->|"Need better evidence"| G
    R -->|"Freeze model and protocol"| E["Separate independent evaluation"]
    E --> U["Separate integration and user-task validation"]
```

| Learning-loop step | What this project actually does | What the teammate must understand |
|---|---|---|
| Gather | Record RGB clips and normal footage, mark event times, map same-pass tracks, review ambiguity, assign session/participant splits | Labels describe events in the original timeline; more overlapping windows do not mean more independent recordings |
| Train | Extract causal observations, build past-only windows, measure baselines, fit and select a GRU with validation | Detection weights and action GRU weights are separate; training learns from examples rather than creating rules from a diagram |
| Preview | Inspect curves, validation metrics, false alerts, lead time, mistakes and unsupported cases | Good training loss or a synthetic demo does not establish generalization |
| Export | Save weights plus schema, normalization, thresholds, labels, horizons, model ID and provenance | A file can be technically loadable while the model remains unsuitable; export does not deploy it |

Teachable Machine's image classifier is not substituted for the GRU, and no
Teachable Machine service is invoked by this workflow. A temporal anticipation
task needs ordered past observations and carefully timed event labels; a
collection of independently classified still images would not preserve that
contract.

## What the models and artifacts mean

- **YOLO11n detector:** recognizes current-frame object/person boxes with
  pretrained detection weights. A successful detection is not a pickup forecast.
- **ByteTrack:** associates detections into tracks. A track ID is a local
  association, not proof of a real identity; switches and occlusions must be
  visible in diagnostics.
- **Pose and interaction extractor:** derives current and past body/object
  information. The `interaction-v1` contract has 149 ordered values and missing
  data masks. Pose availability does not guarantee visible hands in every frame.
- **Feature windows:** the existing cache uses the last 30 sampled rows,
  approximately 3 seconds at 10 Hz. At issue time `t`, inputs stop at `t`; labels
  can describe a future target in `(t, t + H]`.
- **Simple baselines:** `distance_velocity` uses wrist approach information;
  `logistic_regression` learns from a small summary. They test whether sequence
  complexity earns a measurable improvement.
- **Causal GRU:** a unidirectional recurrent network that summarizes past
  feature rows. Encoded inputs contain 149 normalized values followed by 149
  masks per step. It produces scores for `none`, `pickup` and `handover` for each
  configured horizon. It cannot inspect future video during inference.
- **Epoch, loss and validation:** an epoch visits training data; loss measures
  the optimization objective; validation guides architecture selection, early
  stopping, temperature and thresholds. None is an independent final test.
- **Normalization:** train-only means and standard deviations put features on
  a comparable scale; masks preserve missingness. Keep exactly the same values,
  feature order and encoding at inference.
- **Score and threshold:** a score is compared with a validation-chosen operating
  point. The runtime describes it as `softmax_score_not_verified_probability`.
  Do not turn it into a user-facing certainty percentage without independent
  calibration evidence.
- **Artifact:** a directory containing weights and the versioned contract used
  to load them safely. `purpose=test_fixture` means a diagnostic artifact;
  `purpose=trained` records explicitly declared real-RGB provenance, not a
  quality certificate.

The exact implemented contracts are in [DIP-52](../action-anticipation/dip-52.md),
[DIP-53](../action-anticipation/dip-53.md),
[DIP-54](../action-anticipation/dip-54.md),
[DIP-57](../action-anticipation/dip-57.md) and
[DIP-58](../action-anticipation/dip-58.md). Follow those when code-level details
change; do not silently change feature order to match a convenient UI.

## A practical first cycle

### 1. Agree on the task before recording

All members watch one example of each intended action and each hard negative.
Read the [event definitions](../action-anticipation/event-definitions.md).
Write the operator question, proposed benefit and still-pending success criteria
in the [problem validation note](problem-validation.md). Agree which event time
is forecast: pickup first contact, handover receiver contact. Keep completion
separate. If a giver already holds the object at recording start, do not invent
their unseen first contact at time zero.

**Handoff:** agreed definitions, initial setting, coverage sheet, source/session
ID policy, consent/storage decision and a list of unresolved questions.

### 2. Record a technical pilot, then collect the planned batch

Start with a few 15–30 second fixed-camera RGB clips at 720p/1080p and
25–30 FPS. Keep about 5 seconds before contact and 3 seconds after completion.
Verify detection, pose, tracking, timestamp alignment and review tooling before
scaling collection. Those capture settings are a plan, not measured performance.

Record pickups, completed handovers and hard negatives: reach/touch without
lifting, adjusting a bag, offering without transfer, handshakes, passing by and
normal activity. Include occlusion, speed, viewpoint and lighting variation.
Collect uninterrupted normal footage; positive-only snippets cannot establish
false alerts per hour.

The existing [collection guide](../action-anticipation/recording-to-training.md)
proposes a first 100–150 reviewed episodes before a larger batch of 300 pickups,
300 handovers, 600 negatives, 8–12 volunteers and 8–12 hours of normal footage.
These are collection targets, not completed recordings or guarantees of adequate
sample size. Revise the plan explicitly if the chosen setting or feasibility
requires it; keep coverage and the reason visible.

**Handoff:** private originals, recording IDs/hashes, session/participant register,
conditions, coverage counts and known unusable clips. Keep raw people videos
outside Git.

### 3. Extract and review each recording

Use the actual helper and command in
[recording-to-training.md](../action-anticipation/recording-to-training.md).
It reads an existing video; it does not record the webcam. The detector, tracker
and pose extractor produce same-pass tracks/features plus a review template and
provenance. Give every new extraction a new source ID rather than overwriting
an old recording's evidence.

Alikhan organizes review. Watch the whole recording. Set the original-clock
timestamps and map annotation IDs to the tracks produced by that extraction.
Ground-truth giver/receiver roles and retrospective track fixes belong in labels;
they never become input features. Set `reviewed=true` only after checking the
whole recording and all relevant events. An empty unreviewed template must not
quietly produce easy negative windows.

At least two members independently label a shared sample. Record event-class,
identity and timestamp disagreements, their resolution and the accepted
tolerance. Keep ambiguity visible instead of forcing consensus by guessing.

**Handoff:** reviewed labels, mapping evidence, disagreement log, rejected clips
and explicit ambiguity/visibility states.

### 4. Freeze splits before windows and normalization

Assign original sessions and recordings to train/validation/test before cache
creation. Keep adjacent clips, duplicate sources and agreed participant groups
together. A helper can reject one session ID crossing splits; it cannot know
that two differently named participants are the same person. Check the private
register manually. Designate continuous normal-footage use in the evaluation
protocol and do not use held-out normal footage to tune alert thresholds.

Fit normalization only on training values with their masks. Do not recompute
normalization for validation, test or camera inference. Test remains reserved
while architecture, temperature, thresholds and deduplication are chosen.

**Handoff:** versioned manifest/split register and explicit reviewer acceptance.

### 5. Execute the visible local stages

Use the [orchestration guide](README.md). n8n calls a fixed bridge API, which runs
the existing Python commands. The graph shows progression; per-stage records
show actual commands, attempts, log tails, exit codes and output hashes. A
missing real dataset blocks the real run. Never relabel the diagnostic fixture
as the team's recordings to make the graph green.

Review cache counts and class coverage before interpreting training. Compare
baselines at the same false-alert budget. Read learning curves and failure
examples, then compare GRU validation results. If a run fails, preserve evidence,
fix the cause and create a new traceable run as appropriate.

**Handoff:** run ID, profile/purpose, configuration versions, cache/benchmark/
training outputs, artifact hash and an honest conclusion.

### 6. Review the export, then plan independent evaluation

Alikhan hands Aldiyar the immutable artifact, report, model ID, run/config/data
versions, feature schema, train-only normalization and weights hash. Aldiyar
checks the strict runtime contract and file/camera compatibility. A diagnostic
artifact must remain `test_fixture`; the production loader rejects it.

The n8n loop stops at inspection. It does not install a model, change live
settings or run the held-out test. Freeze the model, baseline parameters,
matching rules and protocol before the separate
[DIP-63 evaluation](../action-anticipation/dip-63.md). Measure end-to-end latency
before claiming effective lead time; if latency is absent, report it as absent.
Use target source-video time minus observation source-video time, then subtract
measured end-to-end capture/processing/display latency. If comparable target and
alert-delivery wall times are already available, subtract those directly without
subtracting latency again. Do not mix media and UTC clocks or assume alignment
has been measured. A configured horizon is not measured lead time.
After independent model evaluation, test whether users actually complete the
review task faster and correctly.

**Handoff:** second-member review, reproducible evidence, supported conditions,
known failures and a specific continue/change/stop decision.

## Proposed work packages and completion checks

| Proposed work | Owner | Completion evidence |
|---|---|---|
| Validate the operator problem | Aldiyar | Actual discovery notes, current-method task, success criteria and contrary evidence |
| Accept a first reviewed pilot batch | Alikhan; all record | Manifest, labels, split review, coverage and ambiguity report; no pending templates treated as negatives |
| Reproduce a visible diagnostic run | Aldiyar, then another member | n8n execution and bridge run references, real Python stage logs and `test_fixture` artifact provenance |
| Train and compare a first real-data GRU | Alikhan | Frozen train/validation config, baseline comparison at equal false-alert budget, curves, artifact and failure examples |
| Render honest training/review states | Asylkhan | Actual backend-driven UI evidence; blocked/failed/insufficient-data states; no simulated confidence |
| Integrate a reviewed artifact | Aldiyar | Matching extractor/schema, artifact load checks and file/camera behavior with explicit model ID |
| Run independent evaluation | Alikhan, reproduced by another member | Frozen held-out report, leakage/causality checks, measured latency or explicit absence |
| Validate review-task improvement | Asylkhan with all members | Counterbalanced manual/NVR comparison, correctness, misses, review burden and participant feedback |

## Ready-to-use teammate prompts

Replace local paths and actual issue references deliberately. These prompts do
not authorize creating issues, publishing data, deploying models or claiming
results. Keep each person's work in the shared repository workflow.

### Alikhan: dataset, baselines, GRU and evaluation

```text
I am Alikhan, responsible for data, baselines, causal GRU training and evaluation
in MotionScope. Read CONTRIBUTING.md, docs/orchestration/README.md,
docs/orchestration/problem-validation.md, docs/orchestration/team-playbook.md,
docs/action-anticipation/recording-to-training.md, dip-53.md, dip-54.md,
dip-57.md and dip-63.md, then inspect the actual implementation.

Our problem hypothesis is that a small-site owner/security operator spends too
long locating and reconstructing pickup/handover interactions in footage. We
have not verified business demand or real-data model accuracy. Anticipation is
a research question with a primary 1 s horizon, not a guaranteed capability.
We borrow Teachable Machine's Gather→Train→Preview/Export learning pattern;
we keep the repository's causal sequence model rather than replacing it with
a Teachable Machine image classifier.

First audit actual recordings, provenance and review flags. If no real dataset
exists, identify the exact missing inputs and prepare the recording/review plan.
Do not fabricate labels or treat the public bus-pan video as action data.
Coordinate the first small pilot with all three members. Review full recordings,
same-pass track mappings, first contact versus completion, handover receiver
contact, hard negatives and ambiguity. Freeze session/recording/participant
splits before windows, and normalize on training only. Keep labels and future
identity corrections out of features. Retain normal footage for false alerts.

Use the visible n8n/bridge stages once inputs are ready. A diagnostic run is
test_fixture; it cannot establish action quality. Compare distance_velocity,
logistic_regression and GRU under identical event matching and false-alert
budgets on validation. Preserve configurations, seeds, cache/run/artifact hashes,
curves and failure examples. Do not inspect/tune held-out test or install weights
as part of this loop. Give Aldiyar an immutable reviewed artifact and report.
Prepare independent evaluation only after freezing model and protocol.

Return concrete changed files, commands actually run, observed results,
limitations, missing inputs and the next owner handoff. Do not invent interviews,
measurements, YouTrack IDs or issue status. Write artifacts and PR text in English;
another member reviews before merge.
```

### Asylkhan: truthful frontend and operator review

```text
I am Asylkhan, responsible for MotionScope's frontend. Read CONTRIBUTING.md,
docs/orchestration/README.md, problem-validation.md, team-playbook.md,
docs/api/README.md and the actual frontend/backend contracts before editing.

The operator task is to find and review a candidate pickup/handover in footage:
which anonymous visible track interacted with which object, and when. Track IDs
are not real identities. A forecast/candidate is not a confirmed event. There
is no verified business need or independently measured real-data accuracy yet.

Render actual job/video/track/forecast/history data and original video timing.
DIP-62 history/review UI is merged through PR 39; inspect the merged code and
verify it with actual schemas, then a real artifact and pilot. Do not recreate
completed frontend work or fabricate events to make the history look populated.
Respect coordinate scaling, letterboxing, seeking and frame IDs. Show model ID,
unavailable model, insufficient data, errors, cancellation and blocked reasons.
Do not replace missing GRU output with simulated predictions or display
uncalibrated scores as certainty percentages. Keep test_fixture diagnostics
visibly separate from real-data experiments. n8n is the team's process view;
the operator screen should expose only information useful for reviewing video.

For training-process UI work, inspect GET /api/lab/status and the actual run/stage
responses. Render the server state rather than guessing progress from elapsed
time. Preserve links/references to logs, output hashes and review status where
appropriate. Coordinate schema changes with Aldiyar before implementation.

Help design a timed comparison against the operator's current manual/NVR method:
finding an interaction, verifying its time and participants, misses and irrelevant
candidates reviewed. Counterbalance tool order and use different comparable
footage. Do not claim that training metrics prove user-task improvement.

Return concrete code/UI changes, checks actually performed, screenshots from
real behavior, limitations and next handoff. Use actual issue references only;
write deliverables and PR text in English. Another member reviews before merge.
```

### Aldiyar: extractor, bridge and integration

```text
I am Aldiyar, responsible for MotionScope's detector/tracker/causal features,
backend, local orchestration and artifact integration. Read CONTRIBUTING.md,
docs/orchestration/README.md, problem-validation.md, team-playbook.md and the
current contracts in docs/action-anticipation/ and src/ before changing them.

Keep YOLO11n + ByteTrack and the shared causal pose/interaction extractor truthful:
current/past frames only, explicit missingness, no final track/moving labels or
future-corrected identity as predictors. Check file/camera and training use the
same feature order, schema, encoding and train-fitted normalization.

n8n should make real work observable: dataset validation, cache build, baseline
benchmark, GRU training and output inspection through the local fixed-stage API.
Keep local access/authentication configured; do not expose services publicly.
Show exact stage state, command, attempts, reason, logs and output hashes.
Missing real recordings must stay blocked. A synthetic diagnostic must actually
run the trainer and remain test_fixture, never become a trained production model.
Do not run held-out evaluation or deploy/install weights automatically.

Coordinate problem interviews and measurable review-task/false-alert/lead-time
criteria with the team. Demand and accuracy are still hypotheses. Once Alikhan
supplies a reviewed real-data artifact/report, verify provenance and compatibility
and prepare explicit file/camera integration evidence. Do not infer intent or
theft from a pickup or handover, and do not equate track IDs with real identity.

Return actual changes, commands and observed evidence, unsupported conditions,
open dependencies and a concrete handoff. Do not invent results or issue IDs.
Write project artifacts in English and obtain another member's PR review.
```

## Before a defense or team demonstration

- [ ] Start with the specific operator question and distinguish validated facts
      from hypotheses.
- [ ] Explain detector, tracker, pose/features, windows, baseline and GRU in order.
- [ ] Show both the n8n graph and the corresponding stage evidence.
- [ ] State the run profile/purpose before showing curves or scores.
- [ ] Demonstrate the real-data blocked reason if the dataset is missing.
- [ ] Explain why synthetic trainer success tests plumbing rather than accuracy.
- [ ] Show a failure or unsupported condition and the next corrective action.
- [ ] Identify the real owner and reviewer of each deliverable.
- [ ] Keep independent test and model installation outside this learning loop.
- [ ] State what remains: real reviewed data, independent model evidence and
      measured user benefit, unless those have actually been completed later.
