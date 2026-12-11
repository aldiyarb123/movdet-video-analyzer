# MotionScope local learning lab

The lab makes the team's actual data-to-model process visible in n8n: validate
inputs, build causal windows, benchmark simple models, train the GRU and inspect
the exported results. Each box calls real Python code and leaves inspectable
evidence. A missing dataset is a blocked prerequisite, not a simulated success.

Start with [the specific problem and its validation plan](problem-validation.md).
The current problem hypothesis is that a small-site owner or security operator
spends too long finding and reconstructing person–object interactions in video.
The initial questions are which anonymous visible person picked up or received
a laptop, backpack or suitcase, and when. Business demand, review-time savings
and real-data anticipation quality remain unverified.

## Reading order

The [creation and delivery plan](implementation-plan.md) brings the problem,
phase dependencies, owners, acceptance criteria and evidence into one document.
The matching [Word plan](MotionScope_Project_Plan_EN.docx) is also included for
the team. The [implementation work log](work-log.md) and
[verified execution evidence](../evidence/n8n-learning-lab-verification.md)
record what has actually been implemented and checked.

1. [Problem and measurable success criteria](problem-validation.md): why build
   this, for whom and what evidence would change the team's decision?
2. This guide: what runs locally, what each stage means and how to inspect it.
3. [Team playbook](team-playbook.md): responsibilities, recording-to-review SOP,
   learning concepts, teammate prompts and completion checks.
4. [Evidence template](evidence-template.md): what to preserve for reproduction,
   a PR review or a defense.
5. [n8n setup and commands](../../n8n/README.md): the operational source of truth
   for installation, local startup, workflow import and execution.
6. [Recording-to-training guide](../action-anticipation/recording-to-training.md):
   exact existing extraction, annotation, cache and training contracts.

## What exists and what is still missing

| Component | Current evidence and honest boundary |
|---|---|
| Object detection and tracking | Existing YOLO11n + ByteTrack pipeline processes actual frames; this does not establish action recognition or anticipation quality |
| Pose and interaction features | Existing shared causal feature extractor and missing-data masks; pose can be unavailable or unreliable on particular frames |
| Cache, baseline, trainer and export | Implemented Python stages; synthetic diagnostics exercise execution and compatibility |
| Real pickup/handover dataset | No reviewed real dataset is supplied with this setup; recordings, labels, track mappings, coverage and independent splits are a team dependency |
| Real-trained action artifact | Not supplied; a synthetic test artifact is not a replacement |
| Public bus-pan demonstration | A public Ultralytics transport/vision diagnostic fixture; no reviewed pickup/handover labels and no action-quality evidence |
| Independent model accuracy | Not established by a synthetic run or validation report |
| DIP-62 history and review UI | Merged through PR 39 at main commit `9b88aa8`; real-artifact integration and user-pilot verification remain pending |
| Operator demand and saved review time | Hypotheses until actual interviews and comparative tasks are completed |

This table is a setup snapshot. Update it only with links to actual later
evidence; a completed implementation task or green n8n execution does not supply
missing data or measurements.

The team uses 40 percent as an internal planning target pending the forthcoming
requirements file. It is not an institutional completion assessment. The
[creation plan](implementation-plan.md) keeps implementation progress separate
from real-data and user-quality acceptance.

## Architecture: n8n coordinates; Python does the work

```mermaid
flowchart TD
    Person["Team member: Gather → Train → Preview/Export"] --> N["n8n editor and execution view\n127.0.0.1:5678"]
    N -->|"HTTP requests; fixed stage names"| A["Local FastAPI bridge\n127.0.0.1:8770"]
    A --> V["Validate reviewed dataset and freeze input snapshot"]
    V --> C["src.data.aa_build\npast-only windows + train-only normalization"]
    C --> B["src.evaluation.aa_benchmark\ndistance/velocity + logistic regression"]
    B --> G["src.training.aa_gru\ntrain/validation selection + export"]
    G --> I["Inspect reports, purpose and weights checksum"]
    I --> O["Local run records, logs, metrics and artifact\nout/lab-runs; no automatic installation"]
    A -->|"No usable real data"| X["Blocked with an actionable reason"]
```

The learning pattern comes from
[Google Teachable Machine](https://teachablemachine.withgoogle.com/): Gather,
Train, then Preview/Export. The project uses its own causal GRU and versioned
video feature contract. It does not call Teachable Machine or replace the
temporal task with an image classifier.

**n8n** is the visual coordinator: requests, dependencies, polling, execution
history and visible state. It is not the detector, model trainer, dataset or
scientific evaluator. **The bridge** exposes a small fixed API and launches one
stage at a time. **Existing Python modules** implement the actual data and model
work. **A human reviewer** interprets evidence and decides the next experiment.

## Local start and first visible execution

Run from the repository root in the project's activated Python environment,
with `requirements.txt` and `requirements-ml.txt` installed. Follow
[the setup guide](../../n8n/README.md) for the exact supported runtime and
prerequisites. The local setup pins n8n to
`2.50.9` under `out/n8n-runtime`; it uses npm rather than requiring Docker.

```bash
python n8n/manage.py install
python n8n/manage.py bridge
python n8n/manage.py import --video /absolute/path/to/application-test.mp4
python n8n/manage.py start
python n8n/manage.py run-diagnostic
```

The management commands prepare/start the local n8n setup and its workflow.
Check their printed service URLs, process output and run references. If starting
the Python bridge separately for development, its command is:

```bash
python -m uvicorn src.orchestration.app:app --host 127.0.0.1 --port 8770
```

Do not start a second bridge on an occupied port. Open the n8n editor at
[http://127.0.0.1:5678](http://127.0.0.1:5678) and the bridge's interactive API at
[http://127.0.0.1:8770/docs](http://127.0.0.1:8770/docs).

On first editor access, n8n may require the local owner's account and password.
The user enters those credentials in the editor; they are not a provider API
token. The setup keeps n8n authentication enabled. Local CLI workflow execution
can run before editor account onboarding; importing a workflow does not bypass
the editor's owner setup. No OpenAI, Google or other model-provider key is needed
for the local diagnostic or the local trainer.

The services are local-only. Keep the loopback bindings. This lab is intended for
trusted local work, not a publicly exposed training API.

### What to inspect in n8n

Open the imported workflow, then inspect the corresponding execution. Follow
the path in order and open the nodes' input/output JSON. Connect its bridge run
ID to the persistent run record. The diagnostic must show real commands and
produced files, not hand-written results assigned by a mock node.

Look for the following evidence:

- The run says `profile=diagnostic` and `purpose=test_fixture`.
- Stages proceed in their declared order, with polling while Python is working.
- The baseline stage runs both simple models; the training stage runs the real
  trainer on synthetic feature sequences.
- Completed outputs include paths, sizes and SHA-256 checksums.
- Inspection says the export is `test_fixture`, reports validation as a
  diagnostic only, and leaves `production_ready=false` and `deployed=false`.
- The real-data readiness check gives the actual missing prerequisite until a
  reviewed dataset is configured.

The diagnostic fixture is generated feature/label data for testing the training
path. It is separate from the public bus-pan vision demo and does not train on
that clip. It is deliberately small for execution checks; its metrics do not
describe real people, real scenes or pickup/handover reliability.

## Stage contract and expected evidence

All stages must finish before the following stage can start. The bridge runs one
stage at a time across runs. Exact stage commands and the attempt's evidence are
available in the returned stage record.

| Stage | Inputs and actual operation | Reviewable output | Owner/reviewer |
|---|---|---|---|
| `validate_dataset` | Diagnostic: generate explicit fixture. Real: check configured real-RGB manifest, reviewed labels, train/validation availability, positive events and compatible feature caches; snapshot inputs | Dataset summary, data kind, input fingerprint, frozen run configuration or blocked reason | Alikhan; Aldiyar reviews extractor compatibility |
| `build_cache` | Run `src.data.aa_build` on the run's prepared configuration | Windows, `meta.json`, `stats.json`, masks, train-only normalization, config/data identity | Alikhan; another member checks counts and splits |
| `benchmark` | Run `src.evaluation.aa_benchmark` in development/validation mode | Distance/velocity and logistic-regression reports, operating points, event metrics and provenance | Alikhan; Aldiyar reproduces |
| `train_gru` | Run `src.training.aa_gru` with train/validation only | Learning curves, validation comparison, immutable weights and manifest | Alikhan; Aldiyar reviews export |
| `inspect_results` | Check exported purpose and weights checksum; summarize training output | Inspection JSON, validation metrics/curves, artifact reference and explicit quality limitations | Alikhan + Aldiyar; Asylkhan checks presentation |

Dataset readiness is a prerequisite check. It cannot verify real-world coverage,
participant aliasing, label correctness or consent from JSON alone. Validation
success never replaces the human recording/annotation/split review.

### API for understanding or debugging a run

| Request | Meaning |
|---|---|
| `GET /api/lab/status` | Service state, fixed stages, active work and `real.ready` / `real.reason` |
| `POST /api/lab/runs` with `{"profile":"diagnostic"}` or `{"profile":"real"}` | Create a persistent run (`201`); real run purpose begins as `training_candidate` |
| `GET /api/lab/runs` | List local run summaries |
| `GET /api/lab/runs/{id}` | Full run and stage evidence |
| `GET /api/lab/runs/{id}/journal` | Recorded event sequence and local hash-chain verification; legacy runs remain explicitly unverified |
| `POST /api/lab/runs/{id}/stages/{stage}` with an **empty body** | Request asynchronous execution (`202`); even `{}` is not accepted |
| `GET /api/lab/runs/{id}/stages/{stage}` | Poll status, reason, timestamps, command, logs, exit code, outputs and result |
| `POST /api/lab/runs/{id}/cancel` | Request cancellation of that run's active work |

Stage start requests do not accept a shell command or arbitrary code. Repeating
the request for an already queued/running/completed stage returns its existing
state rather than launching duplicate training. A missing dependency or busy
runner returns `409` with a reason. A missing real input becomes a blocked stage
with its actual prerequisite. Failed, interrupted or cancelled work can be
retried as a fresh attempt; preserve the earlier evidence.

Stage records distinguish `pending`, `queued`, `running`, `completed`,
`blocked`, `failed`, `cancelled` and `interrupted`. Inspect the reason as well as
the state. A process restart can interrupt an attempt; it cannot retroactively
make it completed. The API provides a log tail; complete local logs and outputs
remain in the attempt directory under `out/lab-runs/<run-id>/`.

Run summaries use `ready_for_next_stage` between successful stages. After the
final stage they use `diagnostic_complete` for the fixture profile or
`awaiting_review` for the real profile. A real run reaching review is not a
production release.

```mermaid
stateDiagram-v2
    [*] --> pending
    pending --> blocked: Missing prerequisite
    pending --> queued: Accepted stage request
    blocked --> queued: Prerequisite corrected and retried
    queued --> running: Worker starts
    running --> completed: Command and output checks pass
    running --> blocked: Dataset prerequisite missing
    running --> failed: Command or integrity check fails
    running --> cancelled: Cancellation requested
    running --> interrupted: Bridge restarts
    failed --> queued: Fresh attempt
    cancelled --> queued: Fresh attempt
    interrupted --> queued: Fresh attempt
```

The diagram explains the stage lifecycle; the API is authoritative for the
state observed in a particular run. Completed stages establish that their
commands and integrity checks finished. They do not establish model quality.

### Keep a professional record of each step

New runs retain a journal of creation, blocking, queue/start, completion or
failure, cancellation, restart and retry events. Each entry records a sequence
number, UTC timestamp, stage/attempt/status, reported initiator/workflow context,
metadata, previous hash and event hash. Initial evidence records Git and Python/
dependency versions; later records link input fingerprints, commands and output
checksums. This supplements the stage logs and generated files.

Open **Read training run summary** for metrics and artifacts, then the final
**Read audit journal** node for `verified`, `validation_reason`,
`legacy_unverified` and entries. A blocked workflow stops before that final node;
use its run ID and journal URL to inspect the journal independently. Existing
pre-journal runs remain `legacy_unverified`; do not invent historical entries.

Verification checks the local sequence and hash links. The recorded initiator
is reported context with `authenticated=false`. This is not authenticated
identity, tamper-proof external storage or evidence of real model accuracy; a
person able to rewrite the full local store could also rewrite its chain.

Keep manual work traceable too: interview observations, recording and annotation
reviews, resolved disagreements, split acceptance, experiment/model decisions,
reviewer, date, evidence reference and next owner. See the
[evidence template](evidence-template.md). A professional record includes failed
and blocked work alongside successful runs.

## Enabling a real-data cycle

1. Alikhan and the team supply actual recordings, reviewed annotations and
   same-pass feature caches using the
   [recording-to-training SOP](../action-anticipation/recording-to-training.md).
2. Review the private participant/session register and freeze independent
   train/validation/test assignments before generating windows. Include hard
   negatives and separately identified normal footage.
3. Configure `MOVDET_LAB_DATA_CONFIG` with the absolute path to the existing
   local data JSON, explicitly declaring `data_kind=real_rgb`, manifest,
   `horizons_s` and `primary_horizon_s`. Restart the bridge using that environment
   and create a new run for the new configuration identity.
4. Check `GET /api/lab/status`: read `real.ready` and its reason. Resolve actual
   errors; do not switch a fixture's declaration to real to bypass a gate.
5. Create a real-profile run and execute the same fixed stages. Inspect cache
   counts, class coverage, baseline comparison, curves and failure examples.
6. Hand the artifact and [evidence record](evidence-template.md) to another
   member. A real export can have `purpose=trained`, while the lab remains
   `production_ready=false` until separate quality and integration decisions.

Changing a configuration after run creation requires a new run. Real inputs
are snapshotted for stage consistency; original recordings and private
participant registers still need their own stable provenance and human review.
The trainer fingerprints train/validation content and keeps held-out data out
of selection. Integrity validation may inspect declared dataset files; this lab
does not execute final test scoring or use its results to tune the model.

There is no automatic model installation, live-settings change, publication or
held-out evaluation in this loop. Independent evaluation is a separate frozen
experiment described in [DIP-63](../action-anticipation/dip-63.md). Artifact
integration follows [DIP-58](../action-anticipation/dip-58.md), with explicit
review and a new model version.

## Interpreting success without overclaiming

| Observation | What it establishes | What is still needed |
|---|---|---|
| A diagnostic run completes | Stage wiring, real trainer execution and export/inspection work on an explicit fixture | Real recordings, labels and independent action evaluation |
| A real-data validation report improves | A candidate model looks better on data used for selection | Frozen held-out evaluation at the same false-alert budget |
| A forecast has a 1 s horizon | The configured task considers a target within that future interval | Measured event recall and useful lead time after latency |
| The system detects an object | A current-frame box was produced | Evidence of the interaction and its correct participants/timing |
| An operator completes a demo | The shown path was usable in that instance | Timed, correct review tasks versus the existing method, including misses |

When the result is blocked, the next useful work is often data gathering and
review rather than changing the network. When GRU fails to improve on baselines
under the agreed budget, keep that result and inspect data, features and task
scope. Neither outcome is a reason to fabricate a successful demonstration.

## Official references

- [n8n npm installation](https://docs.n8n.io/hosting/installation/npm/): local npm
  runtime and startup context; the repository pins its tested version.
- [n8n CLI commands](https://docs.n8n.io/hosting/cli-commands/): importing and
  executing workflows locally.
- [n8n HTTP Request node](https://docs.n8n.io/integrations/builtin/core-nodes/n8n-nodes-base.httprequest/):
  bridge requests and returned JSON.
- [n8n executions](https://docs.n8n.io/workflows/executions/): observing execution
  state and inspecting a workflow run.
- [Google Teachable Machine](https://teachablemachine.withgoogle.com/): the
  understandable gather/train/preview/export learning pattern that inspired this
  team's explanation, not its model implementation.
