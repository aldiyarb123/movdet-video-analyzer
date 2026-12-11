# n8n learning lab verification

Verified on 11 December 2026 in Asia/Almaty. The code commit and runtime/source fingerprints are in [the machine-readable receipt](n8n-learning-lab-verification.json).

## Actual executions

- **diagnostic**: n8n execution 7, run `fd3621291a0e48c3b57b5d5ca84cda5a`, outcome `diagnostic_complete`. The saved [journal](n8n-diagnostic-journal.jsonl) has 16 entries; its sequence/hash chain and persisted head were verified both over HTTP and from this exported copy.
- **real**: n8n execution 8, run `23a468d9acc44fcd8a0c65f12af59dfd`, outcome `blocked`. The saved [journal](n8n-real-journal.jsonl) has 4 entries; its sequence/hash chain and persisted head were verified both over HTTP and from this exported copy.
- **Application analysis**: n8n execution 2 uploaded the public H.264 diagnostic to the actual pipeline API, waited for job `29424291faa1`, and retrieved tracks/scoped history. It completed 120 frames at 12 FPS with 8 tracks, 7 moving. This is application verification, not human-action-quality evidence.

The diagnostic executed the actual validation, cache, baseline and GRU modules: 188 training windows, 196 validation windows, three training epochs, a purpose-marked test fixture and validation-loss curves. No production model was installed. The real workflow stopped at validation because MOVDET_LAB_DATA_CONFIG was absent; n8n returned an explicit error rather than substituting fixture inputs. Its blocking event is retained.

## Checks and review

- Full Python suite: **333 passed, 1 skipped** in 36.70 seconds; one existing Starlette/httpx deprecation warning. The skipped optional detector integration needs local YOLO weights. The application workflow separately exercised the already running real pipeline.
- Orchestration coverage: **18 tests** including actual cache/baseline/Torch training/export, explicit reviewed real-data gates, snapshot immutability, restart/retry, cancellation/timeout, source provenance, journal tamper/truncation/head disagreement, audit storage failure and process lifetime under disk errors.
- Workflow coverage: **17 tests**, including actual exported JavaScript predicates, graph rejection paths, bounded polls and profile/context separation.
- Independent review found and fixed three cases before delivery: cancellation could fail to stop a child after storage errors; PID persistence failure could release an untracked child; a busy stage-start response could be discarded and polled for 15 minutes. Fault injection confirmed child cleanup; rejected starts now stop immediately with the original reason.
- CI now installs Node 24 for workflow-expression checks and includes orchestration in the CPU Torch integration job.

## Reproduce

Follow [n8n setup](../../n8n/README.md). The operator completes local owner setup; authentication remains enabled. Import the three workflows, start the bridge, and execute Diagnostic training. Open its final Read audit journal node and require verified=true. Execute Real training without a configured dataset and confirm its explicit blocker. Configure an approved actual application video before running Application analysis.

The public JSONL exports can be checked with src.orchestration.journal.inspect_journal and verify_anchor using the run ID and journal_head from the receipt. Original local execution history, attempts, inputs and logs remain under ignored out/ directories. Existing pre-journal runs stay legacy_unverified; no past events were invented.

## Integration with the latest application

Teammate PR #39 (DIP-62) was merged from main. Its frontend passed 126 tests, build and lint. The actual browser rendered the alert log with filters/exports and the correct empty-history state. No diagnostic forecast was inserted into the application. The relevant training source fingerprint equals that of the final recorded training run; the teammate merge changed frontend/documentation only.

## Limits

No reviewed real RGB action dataset, trained real-data GRU or independent quality measurement was supplied. Validation/test-fixture metrics are not predictive accuracy. The lab neither deploys models nor scores/tunes the held-out final test. A local journal verifies consistency under its stated checks, not authenticated identity or protection against an administrator rewriting the store. These limits are retained in the operational guide and team plan.
