# DIP-76 verification

Date: 22 December 2026 (Asia/Almaty). Branch: `DIP-76-label-comparison`.
Base: `684c63b` (`main` after PR #43/#44). Checked commit: `a4446ba` (all code and
documentation commits of the branch; this evidence file is added after it).

## Automated results

```text
npm run build        (frontend/)
exit code 0 — tsc -b and vite build; bundle 524.07 kB JS (155.85 kB gzip), 18.72 kB CSS
Vite prints its advisory "Some chunks are larger than 500 kB" warning (the bundle was
499.24 kB at DIP-62); the build succeeds.

npm run lint         (frontend/)
exit code 0 — eslint, no problems reported

npm test             (frontend/)
12 test files, 161 passed, exit code 0 (1.07 s); 126 before this branch
```

Frontend environment: Windows 11, Node 26.15.0, npm 11.21.3, Vitest 5.1.2.
`pytest` was not run: DIP-76 changes no Python code, backend or schema.

## What the new tests cover

- **Frame accuracy** (`overlayGeometry.test.ts`, 4 tests): every frame 0…99 999 at 24, 25,
  29.97, 30, 59.94 and 60 FPS — seek → shown frame; exact and microsecond-early media times;
  millisecond-rounded media times; stored seconds → frame and → shown frame. Before the fix
  in `553050d` two of them failed (observed output:
  `fps 24: ms timestamp 0.083 reported 1, expected 2` and
  `fps 24: stored 0.083 s shows frame 1`); after the fix all pass.
- **Binding at marked frames** (`validation.test.ts`, 3 tests): receiver track ending before
  the receiver's first contact is reported at receiver contact and completion; boundary
  frames and a receiver absent at the giver's contact are accepted; no check without FPS.
- **Review status** (`validation.test.ts`, 2 tests): `review_required` without notes is not a
  warning; `ambiguous` without notes is.
- **Comparison** (`labelComparison.test.ts`, 26 tests): identical files fully agree;
  reordered episodes and different ID names bound to the same tracker pair; annotation-ID
  identity for different tracking runs (with warning); several episodes of one object pair
  by closest target; different object or gap above the limit stays unmatched; a timed pair
  is preferred over an untimed no_event; different `source_video_id` and missing FPS are
  refused; session mismatch warns; differences are B − A in frames; millisecond rounding is
  not a difference; tolerance; FPS conversion; summary statistics; handover target is
  `receiver_contact_time` (giver contact differs but target Δ = 0); receiver contact
  difference is a target disagreement; per-action target summary; swapped giver/receiver;
  action disagreement without per-field noise; pickup vs handover target difference;
  outcome/status/visibility/category/participants; deep-frozen inputs are not modified;
  JSON record fields; CSV header and rows; CSV escaping and formula neutralization;
  SHA-256 of exact bytes; `#/compare` route.

## Example export

`docs/action-anticipation/label-comparison.example.json` was produced by the comparison code
(`compareLabelFiles` + `comparisonRecord`) from two synthetic files: the repository fixture
`frontend/src/api/aa/__fixtures__/label-file.example.json` (A) and an edited copy (B:
pickup contact 3.32 s, handover giver contact 10.2 s and receiver contact 11.72 s, cancelled
→ no_event, last episode removed), FPS 25 entered manually, tolerance 2 frames. Result:
3 matched, 1 only in A, 0 action and 1 outcome disagreement, pickup target Δ +3 frames,
handover receiver-contact Δ +6 frames. The SHA-256 recorded for A
(`ccb70291…5e42cbc`) equals `sha256sum` of the same file. These are not real labels.

## Not verified yet

- The comparison screen and the changed annotation screen were not opened in a browser in
  this session; the manual check is listed in the PR.
- Frame identity between the browser and OpenCV on real files (MP4 with B-frames, MKV) —
  manual check with burned-in frame numbers, `dip-76.md` §6.
- No real independent label pairs exist yet; agreement on the nine takes is DIP-67.
