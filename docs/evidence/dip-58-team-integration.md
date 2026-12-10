# DIP-58 team integration follow-up

Date: 10 December 2026 (Asia/Almaty).
Implementation: `DIP-58-team-integration`, PR #32, merged by Asylkhan (`asssoygo`)
at commit `3801a65` after both CI jobs passed. No self-merge was performed.
Evidence follow-up: `DIP-58-video-verification`, based on `main` at `778305d`
(including the merged annotation screen and forecast settings).

## Team updates inspected

- PRs [#26](https://github.com/aldiyarb123/movdet-video-analyzer/pull/26),
  [#27](https://github.com/aldiyarb123/movdet-video-analyzer/pull/27) and
  [#28](https://github.com/aldiyarb123/movdet-video-analyzer/pull/28): merged cache,
  protocol/contracts and GRU training. Training evidence is synthetic only.
- PR [#29](https://github.com/aldiyarb123/movdet-video-analyzer/pull/29): merged
  real jobs/video/tracks frontend. Its exact `8b43d5d` head passed local build,
  lint and all 9 frontend tests.
- PR [#30](https://github.com/aldiyarb123/movdet-video-analyzer/pull/30),
  `bf6fbc1`: open final-evaluation implementation, with no real dataset results.
  It needs the small compatibility patch below when combining with this follow-up.
- PR [#31](https://github.com/aldiyarb123/movdet-video-analyzer/pull/31),
  `ca108ba`: merged annotation UI. Local build/lint, 30 frontend tests and two Python
  export/loader tests passed. Its four-episode exported fixture also passes this
  follow-up's updated label loader, preserving the receiver-contact target.
- PR [#33](https://github.com/aldiyarb123/movdet-video-analyzer/pull/33): merged
  forecast settings and summary, using the runtime schema from PR #32. The combined
  `main` passed build/lint, all 54 frontend tests and all 284 Python tests.

## Changes and checks

1. Tested the real trainer -> export -> restricted runtime loader -> inference
   boundary with actual PyTorch weights. Training and runtime scores agree to
   `atol=1e-6`; the produced records validate against the new runtime forecast
   schema. The test uses synthetic windows and makes no action-quality claim.
2. Synthetic/unverified caches export `purpose=test_fixture`; the production
   loader rejects them. Explicit real RGB provenance is necessary for a trained
   export and remains separate from independent quality evaluation.
3. Run IDs now include streamed train/validation array contents, feature schema,
   normalization and data kind. ZIP timestamp changes do not alter the identity;
   a changed train array does. Held-out test NPZ content is not read. Repeating a
   published run fails before training and preserves weights/results.
4. The implemented runtime schema keeps original source time, integer tracker IDs,
   UTC issue time and quality/state fields. The initial request-oriented forecast
   proposal stays available for its existing examples and is documented separately.
5. The recording helper creates same-pass features/tracks and a pending-review
   annotation template. Duplicate sources, cross-split sessions and mixed real/
   synthetic roots are rejected. A pending template cannot become training negatives.

Commands and results:

```text
python -m pytest -q
282 passed, 1 existing Starlette/httpx deprecation warning (30.09 s)

python -m pytest -q tests/test_aa_gru_training.py tests/test_team_integration.py
11 passed, 1 existing warning (9.48 s; after the final immutable-run change)

npm run build; npm run lint; npm test  # in the isolated PR #29 frontend checkout
build passed; lint passed; 9 tests passed
```

Environment: Apple M1 Pro, macOS 26.2 arm64, Python 3.12.10, PyTorch 2.15.0,
Ultralytics 8.4.231. Local YOLO weights were available for the existing real
detector smoke test. No private recording or trained GRU weights were committed.

## Existing public video diagnostic

The helper read the existing `bus-pan.mp4` fixture on CPU with actual detector and
pose weights: 24 decoded frames, 20 sampled feature frames, complete feature-cache
end record and `annotation_review_pending`. It used `data_kind=synthetic_fixture`
and `source=public` in an ignored output directory. Running `aa_build` then returned
exit code 1 with the expected pending-review message. No labels were fabricated.
This two-second bus clip cannot train or evaluate pickup/handover anticipation.

The first PR #29 browser upload created a real pipeline job for this public file:
`done`, 24 frames at 12 FPS, 4 tracks, 3 moving, no processing error. Chrome then
showed the explicit video decode error for the original FMP4-coded clip. Backend
completion alone does not establish that playback works.

After macOS was unlocked, a separate H.264/yuv420p/faststart copy (five loops of
the public diagnostic, 10 s, 120 frames, 12 FPS, no audio) was uploaded through
the UI. Job `b32daeec3679` progressed from Running to Done with 8 tracks, 7 moving.
Native browser inspection verified decoded video with aligned visible boxes,
selection of track #10 seeking to frame 49 / 4.08 s, stepping to frame 50 / 4.17 s,
playback advancing to frame 90, paused frame stepping, moving-only filtering
(the stationary track disappears), and page reload reopening the same completed
job at frame zero. This is an application smoke test, not action anticipation.
The supplied H.264 test file stays outside Git; the original public file is preserved.

Both GitHub Actions jobs passed for implementation commit `0399471`:
[run 48480003885](https://github.com/aldiyarb123/movdet-video-analyzer/actions/runs/48480003885).
The evidence follow-up changes this document only.

## Combined main verification

After PRs #31, #32 and #33 merged, the complete suite was repeated against `778305d`:
**284 Python tests passed** in 26.67 s (one existing Starlette/httpx deprecation
warning); frontend build/lint passed and **54 frontend tests passed**.

The combined frontend was also opened against the same real backend job. Its
completed result shows 120 frames, 8 tracks, stored settings and the annotation
entry point. Reusing job settings restores `person, car, bus` with features and
forecasting off. Enabling forecasting shows `model_unavailable` and
`HTTP 503 model_not_found` for the absent `action-gru-v1`; it does not fabricate
predictions. Forecast/features were turned back off and the real result was
reopened from history. Camera capture and forecast inference with real trained
weights were not part of this video smoke test.

## Pending evaluation PR compatibility

The [companion patch](dip-58-pending-dip-63.patch) applies only to the open
PR #30 files at `bf6fbc1`, after this follow-up's training/provenance changes are
available. It is not automatically applied to another member's branch or merged.
It switches the evaluation data audit to the same content fingerprint and permits
fixture loading only through pytest injection; production evaluation still rejects
fixture artifacts. The three evaluation tests passed in an isolated combined
checkout (4.00 s). These are synthetic diagnostic results, not final-test metrics.

```bash
# After bringing both reviewed changes into the evaluation branch:
git apply --check docs/evidence/dip-58-pending-dip-63.patch
git apply docs/evidence/dip-58-pending-dip-63.patch
python -m pytest -q tests/test_aa_final.py
```

## Remaining real-project evidence

The video collection issue is in progress and requests the team's own reviewed
pickup/handover/negative recordings. No new concrete training clip or trained
artifact was attached to the inspected training/collection issues, repository
releases or PRs. The [recording-to-training guide](../action-anticipation/recording-to-training.md)
gives the exact intake, review, cache, training and installation steps for all
three members. Real model quality, camera latency with that model and independent
evaluation remain outstanding; DIP-58 must not be closed on these diagnostics.
