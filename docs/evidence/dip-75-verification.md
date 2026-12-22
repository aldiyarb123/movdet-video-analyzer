# DIP-75 verification

Date: 22 December 2026 (Asia/Almaty). Branch: `DIP-75-search-time-study`.
Base: `684c63b` (`main` after PR #43/#44; DIP-76 is a separate branch and not included).
Checked commit: `82f55af` (all code and documentation commits of the branch; this
evidence file is added after it).

## Automated results

```text
npm run build        (frontend/)
exit code 0 — tsc -b and vite build; bundle 521.51 kB JS (154.93 kB gzip), 18.46 kB CSS
Vite prints its advisory "Some chunks are larger than 500 kB" warning; the build succeeds.

npm run lint         (frontend/)
exit code 0 — eslint, no problems reported

npm test             (frontend/)
12 test files, 144 passed, exit code 0 (1.62 s); 126 before this branch
```

Frontend environment: Windows 11, Node 26.15.0, npm 11.21.3, Vitest 5.1.2.
`pytest` was not run: DIP-75 changes no Python code, backend or schema.

## What the 18 new tests cover (`src/api/study/searchStudy.test.ts`)

- Counterbalancing: the 2×2 Latin square for P01–P08; every participant gets both
  conditions and both recordings; balance over four consecutive participants; non-code
  IDs are rejected.
- Configuration: default three tasks per set (event/time, participant/object, hard
  negative), 300 s limit and empty questions; complete configuration passes; missing
  recording, label, question, answer, duplicate task ID and invalid limit are errors; the
  same recording for both sets is an error; non-comparable sets warn; export/import round
  trip and rejection of other files.
- Timer: elapsed seconds from start to submit, capped at the limit; timeout at the limit.
- Trial order: first block then second block, recorded trials skipped per participant.
- Summary: mean/median time, correct/marked share, timeouts, give-ups, unmarked trials;
  empty conditions give no values; per-participant totals for both conditions.
- CSV: exactly `participant_id, condition, task_id, video, elapsed_s, answer, correct,
  timeout`; one decimal; empty `correct` when unmarked; no job ID or wall-clock time;
  escaping and formula neutralization.
- Route `#/study`.

## Not verified yet

- The study screen was not opened in a browser in this session; the manual check is listed
  in the PR.
- **No study sessions have been run. There are no results.** They will be added in a
  separate commit after the sessions with 5–8 participants.
- The MotionScope condition does not include item search (DIP-74 is not ready).
