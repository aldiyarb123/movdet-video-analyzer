# DIP-54: prediction baseline and reproducible benchmark

Issue: [DIP-54](https://movdet-video-analyzer.youtrack.cloud/issue/DIP-54). Owner: Alikhan.
Depends on [DIP-53](dip-53.md) (windows/cache). The same benchmark will score the GRU (DIP-57),
so the GRU's contribution is measured against these baselines.

## Models

| Model | Input at issue time | Score |
|---|---|---|
| `distance_velocity` | Nearest visible wrist: distance to the object rectangle and closing speed (DIP-52 `*_wrist_distance`, `*_wrist_closing_speed`) | `1 / (1 + time-to-contact)`, 0 if the wrist is farther than `max_distance` or not approaching |
| `logistic_regression` | 9 hand/object summary values from the last row and last 1 s (distance, closing speed, visibility, object speed) | L2 logistic regression, balanced classes, numpy, deterministic |

Masked (unavailable) wrists never count as zero distance. Action is not learned: one-person
candidates predict pickup, two-person candidates predict handover.

## Acceptance criteria

| # | Criterion | Implementation | Tests |
|---|---|---|---|
| 1 | Same features, split and event definitions | Reads the DIP-53 cache (`interaction-v1`, manifest splits) and the DIP-47 annotations through `aa_labels`; handover target = receiver's first contact | `tests/test_aa_benchmark.py` |
| 2 | Tune on validation; never use test | `max_distance` and the alert threshold maximise event F1 on `val`; `--report test` only evaluates the frozen choice | `test_test_split_does_not_influence_tuning` |
| 3 | Metrics by action and horizon; false alerts/hour on continuous footage; latency in lead time | Event recall/precision/F1, false alerts per hour, mean/median video lead time per action and horizon; `continuous` split reported separately; effective lead time = video lead time − `system_latency_s` | `tests/test_aa_metrics.py`, `tests/test_aa_benchmark.py` |
| 4 | Data versions, config, matching/dedup rules, reproduction commands; reproduced by another member | `results.json` stores the DIP-53 cache hash and commit, DIP-52 schema header, benchmark config, matching rules, git commit and the two commands; identical inputs give identical results | `test_benchmark_is_reproducible` |

## Matching and deduplication (identical for every model)

- A forecast at `t` with horizon `H` matches an event with target time in `(t, t + H]`, same video,
  action and object track; the pickup participant or the handover receiver must be in the candidate.
- Alerts of the same video, object, people and action with gaps ≤ `grouping_window_s` (1.0 s) are one
  alert group. A group matches at most one event; an event is counted once.
- Unconfirmed (ambiguous/review) events are not required, and alerts matching them are not false alerts.
- Video lead time uses the source video timeline only. `system_latency_s` (set from the measured
  end-to-end latency in DIP-47 latency records) gives a separate effective lead time.

## Reproduce

```bash
python -m src.data.aa_build --config config/aa.example.json
python -m src.evaluation.aa_benchmark --config config/aa_benchmark.example.json            # development, validation
python -m src.evaluation.aa_benchmark --config config/aa_benchmark.example.json --report test  # final, once
```

Output: `out/aa_benchmark/<hash>/results.json` and `report.md`. A second team member runs the same
commands on the same data and compares `results.json` (everything except `git_commit` must match).

## Results and limitations

- Tests use synthetic data only. Real results are produced after the first DIP-51 batch and will be
  attached to the issue; no dataset results are claimed here.
- Windows inside an already started action are not in the DIP-53 cache, so alerts there are not scored.
- `system_latency_s` is 0 until end-to-end latency is measured (DIP-47 latency schema).
