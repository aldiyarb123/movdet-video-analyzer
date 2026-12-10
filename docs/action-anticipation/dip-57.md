# DIP-57: train and select the GRU anticipation model

Issue: [DIP-57](https://movdet-video-analyzer.youtrack.cloud/issue/DIP-57). Owner: Alikhan.
Depends on [DIP-53](dip-53.md) (windows/cache), [DIP-54](dip-54.md) (baselines, metrics) and the
DIP-58 model/artifact contract (`src/vision/gru_model.py`, `anticipation_artifact.py`, `export_gru.py`).

## Behavior

```text
DIP-53 cache (train/val windows, train-only normalisation)
  -> encode_windows (DIP-58: normalised values then masks, 298 inputs per step)
  -> ActionGRU (DIP-58, unidirectional), one output per horizon x {none, pickup, handover}
  -> architecture search, temperature per horizon, thresholds per action/horizon on validation
  -> comparison with DIP-54 baselines at the same false-alert budget (validation)
  -> DIP-58 artifact: manifest.json + weights.pt (out/aa_gru/<run_id>/artifact)
```

Training starts from 2 layers / hidden 128 and compares the grids in `config/aa_gru.example.json`
on validation (primary 1 s event F1, ties by validation loss). Early stopping on validation loss.

## Acceptance criteria

| # | Criterion | Implementation | Tests |
|---|---|---|---|
| 1 | Reproducible from config, seed and data version; learning curves and per-action results | Fixed seed, deterministic PyTorch, single thread; `run_id` from training config + train/validation content fingerprint; `curves.json/csv`, `results.json`, `report.md` | `test_training_is_reproducible`, `test_run_saves_curves_results_comparison_and_valid_artifact`, `test_fingerprint_tracks_content_not_zip_timestamps_or_heldout_data` |
| 2 | Negatives/imbalance; architecture, thresholds, deduplication, calibration on validation | `none` windows and cancelled-action negatives are trained; inverse-sqrt class weights; unobserved/ambiguous labels ignored; architecture grid, temperature (NLL) and per-action thresholds (event F1 with the DIP-54 1.0 s alert grouping) on validation | `test_class_weights_upweight_rare_events`, `test_unobserved_and_ambiguous_labels_are_ignored`, `test_temperature_calibration_reduces_overconfidence` |
| 3 | GRU vs baseline at the same false-alert budget | Best event recall with false alerts/hour ≤ `false_alert_budget_per_hour` for the GRU and each DIP-54 baseline, per horizon, on validation | `test_run_saves_curves_results_comparison_and_valid_artifact` |
| 4 | Artifact with weights, schema version, normalisation, horizons, labels, thresholds, model_version, config | Exported with DIP-58 `export_artifact`; validated by DIP-58 `read_artifact` (SHA-256, schema); training provenance = DIP-53 data hash + split hash + run ID | same test |
| 5 | Past observations only; test reserved; no unmeasured 2 s claim | Inputs are DIP-53 past-only windows; unidirectional GRU; the test split is never read (DIP-63); every horizon in the artifact has its own validation numbers | `test_test_split_does_not_change_the_model` |

Decision rule is the DIP-58 runtime rule: argmax label per horizon; a handover needs two people;
an alert is issued when the label's calibrated probability ≥ its threshold.

## Reproduce

```bash
pip install -r requirements.txt -r requirements-ml.txt
python -m src.data.aa_build --config config/aa.example.json
python -m src.training.aa_gru --config config/aa_gru.example.json
# install for the app (DIP-58), choosing a new model ID:
cp -r out/aa_gru/<run_id>/artifact models/anticipation/action-gru-v1
```

Weights stay out of Git (`*.pt` is ignored). Record the run ID and `weights_sha256` in the issue.

For new recordings, follow [recording-to-training.md](recording-to-training.md).
The cache records `data_kind`: `real_rgb`, `synthetic_fixture` or `unverified`
(the backward-compatible default). Only an explicit real RGB declaration exports
`purpose=trained`. Synthetic and unverified runs export `test_fixture` and cannot
be installed for production inference. Known test-cache metadata remains synthetic
even if a copied configuration declares real data. A real-data declaration is
provenance, not a quality certificate.

The data fingerprint streams the contents of the train/validation NPZ arrays and
includes their feature schema and train-only normalization. ZIP timestamps do not
change the identity; array changes do. The held-out test NPZ is never opened for
this fingerprint. Existing artifact directories are immutable: use a new
`model_version` or `output_dir` for a repeated run instead of overwriting weights.

## Results and limitations

- Tests use synthetic data only (no quality claim). Real results are produced after DIP-51 data and
  attached to the issue with `report.md` and `curves.csv`.
- Validation numbers select the model; final quality comes only from DIP-63 on the test split.
- Temperature is fitted on validation; this alone does not establish probability calibration.
  Runtime uses `softmax_score_not_verified_probability`; do not show a percentage until
  calibration is verified on independent data.
- The CPU GRU CI job installs PyTorch and runs training, export/runtime and contract tests.
  The regular Python job can skip Torch-specific tests when PyTorch is unavailable.
