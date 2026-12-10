# DIP-53: feature cache and training-window loader

Issue: [DIP-53](https://movdet-video-analyzer.youtrack.cloud/issue/DIP-53). Owner: Alikhan.
Inputs: DIP-47 annotations ([annotation schema](../schemas/action-anticipation/annotation.schema.json))
and DIP-52 feature caches (`features.jsonl`, [contract](feature-contract-v1.json)).

## Behavior

```text
manifest.csv -> label files (DIP-47 annotations + track_ids)  -> validated events
             -> features.jsonl (DIP-52, interaction-v1)         -> checked caches
events + caches -> past-only candidate windows -> train-only masked normalisation
                -> out/aa_cache/<config-hash>/{windows_<split>.npz, meta.json, stats.json}
```

For every candidate (object + one or two people) and every sampled row that DIP-52
marked `ready`, the window is the last 30 rows (3 s at 10 Hz) ending at issue time `t`.
For each horizon H in 0.5 / 1 / 2 s (1 s is primary) the label is the nearest positive
event of the same object and person with its target time in `(t, t + H]`, else `none`.

| Target | Time |
|---|---|
| Pickup | `contact_time` |
| Handover | `receiver_contact_time`: the receiver's first contact in a confirmed transfer; the receiver must be in the candidate. Completion is stored separately; contact without transfer is a `no_event` (`cancelled`) negative |

## Acceptance criteria

| # | Criterion | Implementation | Tests |
|---|---|---|---|
| 1 | Schema, IDs, timestamps, contact, frame alignment; ambiguous separately | `src/data/aa_labels.py` validates every annotation against the DIP-47 schema, links IDs to tracker IDs, checks time order and one split per session; `src/data/aa_features.py` checks source ID, increasing frame IDs/timestamps, feature length and the complete `end` record. Ambiguous/review annotations are kept and listed in `meta.json`; their windows have `ambiguous=true` | `tests/test_aa_labels_features.py` |
| 2 | Public RGB through the same extractor; no 3D skeletons | Only `rgb` recordings with a DIP-52 `features.jsonl` are used; `skeleton3d` rows are skipped and listed; caches with another schema, config or pose model are rejected | `tests/test_aa_cache.py` |
| 3 | Versions stored, split kept, normalisation on train only | `meta.json`: DIP-52 schema header (pose model, Ultralytics version, config), git commit, config hash, per-recording split; mean/std from train windows using masks only | `tests/test_aa_cache.py` |
| 4 | Windows end before contact; no whole-track/final moving/future; no false `none` | Inputs are DIP-52 current-frame rows only; target > `t`; rows inside a started action skipped; `none` only when `t + H` is observed; not-ready rows are *insufficient data*, not *no event* | `tests/test_aa_windows.py` (incl. replacing the future does not change past inputs) |
| 5 | Cancelled and negative windows; reproducible from config | `negative_tags` (`cancelled`, `no_event`), counts in `stats.json`; one command, same config gives the same folder | `tests/test_aa_windows.py`, `tests/test_aa_cache.py` |

## Data layout

```text
annotations/aa/manifest.csv        source_video_id, session_id, source, modality, split, label_path, features_path
annotations/aa/labels/<id>.json    {"source_video_id", "session_id", "track_ids": {...}, "annotations": [...]}
<features_path>                    DIP-52 features.jsonl (not committed; out/ is ignored)
```

`split` is `train`, `val`, `test` or `continuous` (long normal footage for false alerts per hour).
`track_ids` maps annotation IDs (`person_01`, `object_01`) to tracker IDs in that recording's
feature cache. It is ground truth only and never a model input. The DIP-50 annotation screen
should produce it.

## Reproduce

```bash
pip install -r requirements.txt -r requirements-ml.txt
# per recording, DIP-52:
python -m src.vision.detector_tracker <video> --classes person laptop backpack suitcase \
  --source-id <source_video_id> --features-out out/<source_video_id>/features.jsonl --out out/<source_video_id>/tracks.json
python -m src.data.aa_build --config config/aa.example.json
python -m pytest -q tests/test_aa_labels_features.py tests/test_aa_windows.py tests/test_aa_cache.py
```

## Results and limitations

- Tests use synthetic annotations and feature caches only (`tests/aa_helpers.py`).
- Real window statistics are produced after the first DIP-51 batch is recorded and annotated;
  they will be attached to this issue then. No dataset results are claimed here.
- Person-slot order follows tracker IDs; slot-order augmentation belongs to training (DIP-57).
