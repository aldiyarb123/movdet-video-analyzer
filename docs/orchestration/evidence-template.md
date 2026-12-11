# Run and review evidence template

Copy the fields below into a local run note or reviewed issue/PR evidence. This
file is a blank template. It contains no experimental results. Keep recordings,
local paths containing personal information, participant registers and weights
out of Git. A sanitized report can refer to stable IDs and checksums.

## Identity and provenance

| Field | Record |
|---|---|
| Reviewer / date | |
| Purpose | `test_fixture` / real-data experiment / independent final evaluation |
| n8n execution ID and workflow version | |
| Bridge run ID / profile / stage | |
| Journal verification / validation reason / legacy state | |
| Journal first and last sequence / final event hash | |
| Reported initiator / workflow ID / execution ID | |
| Git commit and working-tree changes | |
| Python / PyTorch / Ultralytics / n8n versions | |
| Dataset version / data kind | |
| Original recording IDs / hashes | |
| Session and participant split register version | |
| Annotation review state / reviewer / unresolved cases | |
| Feature schema / pose model / extractor config | |
| Cache hash / training configuration / seed | |
| Model version / weights SHA-256 / artifact purpose | |
| Benchmark matching / grouping / thresholds / horizons | |
| Output files with SHA-256 | |

Do not describe a changed working tree only by its base commit. Record relevant
uncommitted changes or preserve the patch privately so another member can
reproduce the run. `data_kind=real_rgb` records a declaration of provenance; it
does not certify accuracy, annotation quality or suitability.

## Stage evidence

| Stage | Status | Input reference | Command / attempt | Output and hash | Reviewer conclusion |
|---|---|---|---|---|---|
| `validate_dataset` | | | | | |
| `build_cache` | | | | | |
| `benchmark` | | | | | |
| `train_gru` | | | | | |
| `inspect_results` | | | | | |

Allowed descriptions must match observed state. Record a missing dataset as
blocked, a command exception as failed, and an unexecuted stage as pending.
Do not relabel a diagnostic stage as real training. Preserve the reason and log
tail for a failure; do not paste secrets or private video paths into a public PR.

## Data and causal checks

- [ ] Original source, permission/consent decision and data storage are recorded.
- [ ] Whole recordings were reviewed; timestamps use the original video clock.
- [ ] Pickup contact and handover receiver contact follow the shared protocol.
- [ ] Cancelled, ambiguous and occluded cases remain distinguishable.
- [ ] Track mappings come from the same extraction pass; retrospective mappings
      remain labels rather than inputs to the predictor.
- [ ] Sessions, original recordings, duplicate clips and agreed participant
      groups do not cross train/validation/test.
- [ ] Normal-footage evaluation is separately identified and reviewed.
- [ ] Normalization is fitted only on training windows and bundled in the artifact.
- [ ] Inputs end at issue time; no future frames, final motion classification or
      future-corrected IDs are used as features.
- [ ] Architecture, threshold, temperature and alert grouping use validation
      only; the held-out set was not used to choose the model.

## Results and interpretation

Record counts as well as rates. State `not measured` when evidence is absent.
Validation results select a model; they are not final independent quality.

| Measure | Distance/velocity | Logistic regression | GRU | Data/split and limitation |
|---|---|---|---|---|
| Event precision / recall / F1 by action and horizon | | | | |
| False alerts/hour; normal footage hours | | | | |
| Video lead time: median / distribution | | | | |
| Effective lead time with measured latency | | | | |
| Misses / visibility / track-association failures | | | | |
| Artifact load and file/camera compatibility | | | | |

For user validation, attach timed manual/NVR-versus-assisted tasks separately:
task completion time, correctness, misses, irrelevant candidates reviewed,
footage length, tool order and participant count. Training metrics do not
substitute for that evidence.

For useful lead time, record the clock basis: target source-video time minus
observation source-video time, then subtract measured end-to-end capture,
processing and display latency. If comparable target and alert-delivery wall
times are already available, subtract those directly without subtracting latency
again. Do not mix media and UTC clocks or report a configured horizon as measured
lead time. State when clock alignment or latency has not been established.

## Review and decision

- **What was observed:**
- **What this run establishes:**
- **What remains unmeasured:**
- **Known failure examples and coverage gaps:**
- **Second member's reproduction command and result:**
- **Decision:** continue / correct labels / collect missing cases / change model /
  change product scope / stop.
- **Next owner and concrete output:**
- **Issue / PR / evidence reference:** use actual existing references only.

Screenshots of n8n are useful navigation evidence, but the run JSON, command,
logs, input versions, output hashes and reviewer conclusion establish what
actually ran. A green workflow cannot establish scientific validity by itself.

For new runs, inspect `/api/lab/runs/<id>/journal` and preserve its verification
result. Include blocked, failed, interrupted and retry events. A local hash-chain
check verifies the recorded sequence under its integrity checks; reported
initiator context is not authenticated identity and the chain is not tamper-proof
external storage. Legacy runs without a journal remain explicitly unverified.
Manual data/research/review decisions also need a dated owner and evidence link.
