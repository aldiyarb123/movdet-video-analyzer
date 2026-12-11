# Local n8n learning lab

This setup makes MotionScope's processing and training steps executable and inspectable in n8n. It uses the existing Python cache, baseline and GRU modules. The adapted Teachable Machine loop is **gather/review → train → inspect/preview → export/review**. The full [team guide](../docs/orchestration/README.md), [problem definition](../docs/orchestration/problem-validation.md) and [team responsibilities](../docs/orchestration/team-playbook.md) explain the purpose of each stage.

## What is installed

- n8n **2.50.9**, isolated under `out/n8n-runtime/`, with Node.js **24**. The Docker daemon on the verified Mac was not running, so this delivery uses n8n's supported npm installation method. It does not change a global npm installation.
- A local FastAPI training bridge on **127.0.0.1:8770**. It starts fixed Python modules, persists run/stage identities and keeps attempts/logs/outputs.
- Three built-in-node workflows: **Diagnostic training**, **Real training**, and **Application analysis**.
- n8n state, execution history and its generated credential-encryption configuration under `out/n8n-local/user/`. Keep this directory private and preserve it across restarts.

The pinned 2.x npm distribution is intentional; n8n 3.x uses other installation methods. The workflows use Manual Trigger, Edit Fields, HTTP Request, Wait, If, Stop And Error, Read/Write Files and explanatory Sticky Notes. No provider API key, LLM node, community node or shell-execution node is required.

## First installation on a teammate's machine

Use the repository branch/PR containing this directory. Commands below run from the repository root. Install Node.js 24 and an appropriate Python version (the verified environment used Python 3.12), then activate the project's Python environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt -r requirements-ml.txt
python n8n/manage.py install
python n8n/manage.py bridge
python n8n/manage.py import --video /absolute/path/to/application-test.mp4
python n8n/manage.py start
```

On Windows, activate with `.venv\Scripts\Activate.ps1` in PowerShell and use the installed Python executable. macOS is the verified runtime; Windows process management has not been verified. The helper deliberately refuses to kill recorded processes on Windows; use Task Manager after checking the recorded PID.

Open **http://localhost:5678**. If n8n shows **Set up owner account**, the operator creates the local owner account and enters their own password. The assistant does not invent or collect this password. This is the local instance owner, separate from a cloud subscription. The imported workflows already belong to the instance's initially seeded owner project. No authentication is disabled to skip setup.

The helper imports into project-specific local state. The three workflows have stable project IDs. Re-importing updates those same workflows; create a copy first if you have manually edited them in n8n and want to keep the edits. Import does not publish webhooks or schedules.

## Use it day to day

Activate the Python environment, then:

```bash
python n8n/manage.py start-all
python n8n/manage.py status
```

In n8n open a workflow and click **Execute workflow**. Click each executed node to inspect input/output. Open **Executions** for saved runs, including failures. The exported workflows explicitly save successful, failed and manual runs plus node progress. The rightmost training node returns the complete bridge run and inspection report.

The diagnostic profile calls the actual modules on synthetic feature/annotation fixtures. It creates a three-epoch model export with `purpose=test_fixture`; it is never installed into the application's production model directory. Its loss curve is a software execution check, not a real action-quality result.

CLI execution also stores n8n execution history and can be used before completing owner setup:

```bash
python n8n/manage.py run-diagnostic
python n8n/manage.py run-real
python n8n/manage.py run-analysis
```

The real workflow is expected to fail at its explicit prerequisite gate until reviewed real data is configured. Its error must show the bridge's reason. The application workflow needs the application backend already running on **127.0.0.1:8768**; edit **Application configuration → api_url** for your deployment, or import with `--api-url http://127.0.0.1:8000` when using the standard backend port. It uploads the configured file, waits for the actual analysis job, then reads its tracks and scoped alert history. Its default settings use person/bus and keep features, forecasts and alerts off. Change the configuration deliberately for an actual interaction experiment.

The sample used during verification is a public Ultralytics bus-image pan/loop diagnostic. It validates transport, analysis and playback. It is not real pickup/handover footage or a model-quality dataset.

## Configure real training

First follow [recording-to-training.md](../docs/action-anticipation/recording-to-training.md): record RGB sessions, extract same-pass features/tracks, review contact/receiver-contact/completion timestamps, map track IDs and assign disjoint recording/session splits. Every label file entering this lab must explicitly contain `reviewed: true`.

Then set the existing local dataset config before starting the bridge:

```bash
export MOVDET_LAB_DATA_CONFIG=/absolute/path/to/data/aa/dataset.json
python n8n/manage.py stop
python n8n/manage.py start-all
python n8n/manage.py run-real
```

The bridge freezes input files into an immutable attempt directory after validation. Later stages verify that snapshot identity. A successful real run ends **awaiting_review**, with validation results and an exported artifact. It does not run the independent held-out evaluation or install a model. Use the existing [final evaluation procedure](../docs/action-anticipation/dip-63.md) and review the results before choosing an application model ID. The lab's `production_ready` remains false: this workflow does not certify deployment readiness.

The initial training hyperparameters are explicit in the generated `train_gru/attempt-*/config.json`: real profile searches hidden sizes 64/32, one layer, up to 40 epochs with early stopping; diagnostic uses hidden size 8 and three epochs. The same configured horizons and primary horizon are preserved. Thresholds are selected on validation. Edit version-controlled bridge configuration in a reviewed change for a different experiment; workflow HTTP requests cannot submit Python code, shell commands or arbitrary training commands.

## Inspect the evidence

```text
out/lab-runs/<run-id>/
  run.json
  journal.jsonl                  append-only lifecycle records and SHA-256 links
  private.json                    local source-config identity; keep private
  stages/<stage>/attempt-0001/
    stdout.log
    stage-result.json             validation/inspection stages
    config.json or data.json      actual fixed-module configuration
    input/                        frozen reviewed data in validation stage
    cache/ or output/             generated cache, baseline/training outputs

out/n8n-local/
  bridge.log, editor.log
  bridge.json, editor.json        managed process receipts
  executions/*.log               CLI node-output logs
  imports/*.json                 runtime-specific workflow copies
  user/.n8n/                    n8n database/settings; private
```

Bridge endpoints are also documented at **http://127.0.0.1:8770/docs**. `GET /api/lab/status` reports real-data readiness and recent runs. `GET /api/lab/runs/<id>` includes all stage states, commands, timestamps, log tails, output paths/checksums and final curves/metrics. Paths in the public run response are relative to that run.

### Verify the step journal

Both training workflows report their n8n workflow/execution IDs when creating a run and end with **Read audit journal**. `GET /api/lab/runs/<id>/journal` returns the retained events and their verification result. New runs record creation, dependency/busy blocks, queue/start, completion/failure, cancellation, recovery and retries. Entries contain UTC times, stage/attempt/status, reported initiator, metadata, sequence and linked SHA-256 hashes. Run creation records Git/Python/dependency provenance; later records link commands, input identities and output checksums.

Require `verified=true` and read `validation_reason` before accepting a run as audited. A local hash chain detects sequence/content inconsistencies under its checks; it does not authenticate a person, prevent a local administrator rewriting the whole store or establish model quality. The request's initiator is explicitly self-reported. Existing pre-journal runs are `legacy_unverified`; their missing history is never invented. Create a new run for complete records. An audit storage/integrity failure blocks new computation instead of silently claiming successful recording.

Keep manual decisions in the [evidence record](../docs/orchestration/evidence-template.md) too: recording/label reviews, disagreements, accepted splits, model decisions, reviewer, date, evidence reference and next responsible person. n8n node history covers orchestration; it does not manufacture evidence for work performed outside the workflow.

Each stage POST is asynchronous and idempotent for an active/completed stage. Failed, blocked or interrupted stages retry in a new attempt directory. One stage runs at a time. Polling is bounded to 15 minutes per stage in n8n; the bridge has a separate configurable subprocess timeout (default one hour). If a real training stage legitimately needs longer, raise the workflow polling limit and bridge timeout together. A n8n polling timeout stops waiting; explicitly cancel the bridge run if the underlying computation should also stop:

```bash
curl -X POST http://127.0.0.1:8770/api/lab/runs/RUN_ID/cancel
```

Never edit a stored artifact or a diagnostic purpose flag to make it appear ready. Future changes to a recording/config need a new run. The original training fingerprint excludes held-out test contents for model selection; the lab snapshot identity additionally records all declared input files for audit.

## Restart, stop and troubleshoot

```bash
python n8n/manage.py stop
python n8n/manage.py start-all
```

Stopping preserves all data. The helper sends a graceful stop only to its recorded process group after checking its start identity; it does not stop other applications on ports 8000/8080 or other n8n installations. A bridge restart marks unfinished attempts interrupted. Existing completed runs remain inspectable.

| Symptom | Check/action |
|---|---|
| n8n shows owner setup | The operator completes local setup; do not disable authentication |
| Real dataset blocked | Read `validate_dataset.reason`; set the data config, complete review or correct session splits, then create a new run |
| HTTP Request connection refused | Run `python n8n/manage.py status`; start the bridge/application backend and check the configured ports |
| File cannot be read | Use `import --video` to copy your file under `out/n8n-inputs/`; that is n8n's restricted file directory |
| No model in the application | The lab does not deploy; follow artifact review and the existing integration guide |
| Stage failed | Open its n8n node and bridge log tail; retain the failed attempt before fixing inputs/retrying |
| Long-running stage | Inspect its log/status; adjust both polling/subprocess budgets deliberately or cancel the bridge run |
| Port already in use | The helper refuses to adopt/stop an unknown service. Choose a reviewed alternate port/configuration |
| npm warnings | The pinned distribution has upstream dependency warnings. The verified workflows use its built-in nodes; record the actual installed version and retain the local lockfile |

All services bind to loopback. Teammates run the setup on their own machine; this is not a public team server. Private datasets, videos, runtime configuration, passwords, n8n state and generated model weights stay in ignored local directories.

## Sources and verification

- [Official n8n npm installation](https://docs.n8n.io/hosting/installation/npm/)
- [Official n8n server CLI: import and execute workflows](https://docs.n8n.io/hosting/cli-commands/)
- [Google Teachable Machine](https://teachablemachine.withgoogle.com/) and its [official community repository](https://github.com/googlecreativelab/teachablemachine-community)
- [Detailed team guide and acceptance evidence](../docs/orchestration/README.md)

The delivery evidence records actual n8n CLI execution IDs, the diagnostic run, the real-data blocker and the actual application job. Synthetic validation scores are excluded from any claim of real prediction accuracy.
