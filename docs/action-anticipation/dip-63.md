# DIP-63: independent evaluation of anticipation quality and causality

Issue: [DIP-63](https://movdet-video-analyzer.youtrack.cloud/issue/DIP-63). Owner: Alikhan.
Inputs: frozen DIP-57 GRU artifact, frozen DIP-54 baselines (validation results), DIP-53 test and
continuous windows, DIP-47 latency records and team control-scenario results.

## Behavior

```text
DIP-57 artifact (thresholds, temperature)  ─┐
DIP-54 results.json (val params/thresholds) ─┼─> test + continuous windows -> DIP-54 matching rules
DIP-53 cache + annotations                  ─┘     -> metrics, checks, robustness, controls
                                                   -> out/aa_final/<run_key>/{results.json, report.md, runs.log}
```

Nothing is tuned: GRU thresholds come from the artifact and baseline thresholds from the DIP-54
validation run. The GRU is scored through the DIP-58 runtime loader (`LoadedGRU.scores`) with the
DIP-58 decision rule.

## Acceptance criteria

| # | Criterion | Implementation |
|---|---|---|
| 1 | Both actions, 0.5/1/2 s: early event recall, precision, false alerts/hour, useful lead time with latency | Per horizon, model and action on test; false alerts/hour on test and on continuous footage; useful lead time = video lead time − median measured end-to-end latency (DIP-47 latency records; reported as not measured otherwise) |
| 2 | Fixed matching and deduplication; baseline under the same conditions | The DIP-54 rules (`MATCHING_RULES`, 1.0 s grouping) for every model, same windows, same events |
| 3 | Future frames do not change earlier features/forecasts; split, normalisation, leakage | `future_change_does_not_change_past_forecasts` replaces every feature after a cut and compares GRU probabilities before it (must be identical); feature-level causality is tested in DIP-49/DIP-52. Checks: sessions disjoint, test videos unseen, artifact normalisation equals DIP-53 train-only statistics, artifact trained on this data version, same extractor |
| 4 | ID switches, poor visibility, FPS/latency, camera loss, invalid input | Counts of DIP-52 quality flags (`possible_id_switch`, `poor_visibility`, `missing_pose`, `time_gap`, ...), insufficient-data rows, feature sample rate per recording, recall by annotated visibility, latency mean/median/p95; camera loss and invalid input from `docs/evidence/dip-63-controls.json` (filled by the team from DIP-56/DIP-14 checks) |
| 5 | Test manifest, versions, config, commands, errors, supported conditions; reproduction; no silent retuning | `results.json`: test/continuous recordings with label and feature SHA-256, model version and weights SHA-256, data version, baseline results SHA-256, config, commands, errors, supported conditions. A second run of the same final test is refused unless `--rerun-reason` is given; reruns are logged with whether metrics were identical |

## Reproduce

```bash
python -m src.data.aa_build --config config/aa.example.json
python -m src.evaluation.aa_benchmark --config config/aa_benchmark.example.json          # DIP-54, validation
python -m src.training.aa_gru --config config/aa_gru.example.json                        # DIP-57
# install and activate the frozen model through the DIP-69 API (uvicorn src.backend.app:app running)
curl -s -X POST http://127.0.0.1:8000/api/anticipation/models -F model_id=action-gru-v1 \
     -F manifest=@out/aa_gru/<run_id>/artifact/manifest.json -F weights=@out/aa_gru/<run_id>/artifact/weights.pt
curl -s -X POST http://127.0.0.1:8000/api/anticipation/models/action-gru-v1/activate
# set baseline_results in config/aa_final.example.json to out/aa_benchmark/<hash>/results.json
python -m src.evaluation.aa_final --config config/aa_final.example.json                   # once
python -m src.evaluation.aa_final --config config/aa_final.example.json --rerun-reason "reproduction by <name>"
```

The upload is rejected (and nothing is installed) if the artifact does not match the runtime
feature contract, class order or weights SHA-256; see [DIP-69](dip-69.md). Fallback without a
running API: copy the directory by hand with
`cp -r out/aa_gru/<run_id>/artifact models/anticipation/action-gru-v1`. `aa_final` reads the
artifact by `model_id` from `model_root`, so both ways give the same files; only the API path
validates them and records the activation.

Exit code 1 if any integrity check fails; such results must not be reported.

## Results and limitations

- Tests use synthetic data only. Real results require the frozen DIP-57 model, DIP-51 test and
  continuous recordings, latency records (DIP-58/DIP-59) and filled control scenarios.
- DIP-60 (alerts/history API) is a dependency for live alert behaviour; this evaluation covers the
  forecasts themselves.
- Windows inside an already started action are not in the DIP-53 cache and are not scored.
