# Implementation work log

Recorded on 11 December 2026. This log records development and verification; experiment lifecycle events are retained in each run journal. Earlier history is not reconstructed. All real-data quality and user-benefit claims remain pending their own evidence.

| Step | Work and result | Retained evidence |
|---|---|---|
| 1 | Agreed on local n8n and adapting the understandable Gather Train Preview Export learning loop to the project's GRU | Team plan and n8n guide; user confirmed this scope |
| 2 | Defined the operator's person–object review problem, its hypotheses, boundaries and measurable validation tasks | problem-validation.md; interviews and task measurements explicitly pending |
| 3 | Created isolated branch DIP-46-n8n-training-workflows from main 6fd58d5 | Git history; original worktrees preserved |
| 4 | Installed pinned n8n 2.50.9 with Node 24 in ignored local runtime directories; authentication remained enabled | npm runtime lockfile and n8n state retained locally; operator completed owner setup |
| 5 | Implemented fixed-module asynchronous validation, cache, baseline, GRU and inspection stages with immutable attempts and local logs | src/orchestration; n8n workflow definitions |
| 6 | Executed diagnostic learning and actual application upload through n8n | Initial executions 1/4 and application execution 2; job 29424291faa1 completed 120 frames / 8 tracks / 7 moving |
| 7 | Confirmed real training stops when reviewed data is not configured, without substituting fixtures | Real execution 3 and subsequent recorded blocker runs |
| 8 | Added per-split example/session summaries, snapshot checks, source/runtime provenance and linked event journals with persisted head checks | Journal tests; initial audit-enabled executions 5/6; source commit ddf5bcf |
| 9 | Checked journal changes, complete-tail truncation, uncommitted suffixes, retries, recovery, cancellation and storage failures | Tests verify blocked computation on inconsistent history; legacy runs remain unverified |
| 10 | Independent review found three concrete failure cases and the implementation corrected them | Cancel/close and PID-persistence fault tests; rejected stage POSTs now stop immediately instead of polling a pending stage |
| 11 | Repeated independent checks and complete local suite after fixes | 333 passed, 1 optional model-backed test skipped;18 orchestration tests and17 workflow tests; source commit d966e12 |
| 12 | Executed the final source version through n8n and exported verified records | Diagnostic execution 7: 16 events; real execution 8: 4 events, correctly blocked; JSONL and verification receipt in docs/evidence |
| 13 | Rendered and inspected the complete English project plan with role assignments and acceptance gates | MotionScope_Project_Plan_EN.docx, 12 pages; matching implementation-plan.md |
| 14 | Published repository delivery and extended CPU CI coverage | PR #40 references DIP-46; initial CI passed; separate team review remains required before merge |
| 15 | Integrated the already approved DIP-62 frontend update from main 9b88aa8 and updated the plan | 126 frontend tests, build and lint passed; real browser displayed the alert log and correct empty state; training source fingerprint unchanged |

The operator's later diploma requirements file will be mapped to these actual artifacts. The team's 40 percent target is a planning objective; no institutional completion percentage is asserted without that comparison. The current delivery is a working engineering milestone, including the video-analysis application and visible technical learning cycle. Reviewed real recordings, a trained real-data model, independent evaluation, real-data verification of the merged review interface and measured operator value remain distinct acceptance tasks.

## How to continue recording work

For each manual task record the issue/step, responsible person, reviewer, date, input reference, decision, output/evidence and next action using evidence-template.md. Keep rejected results and contrary evidence. For each automated run retain its n8n execution, bridge run, journal verification, Git/source identity and output checksums. A retry creates a new attempt rather than overwriting the failed one. New source/data/model versions require a new run.
