# From recordings to a real anticipation model

This guide connects capture, feature extraction, annotation and model training.
Use the reviewed team recordings for training and evaluation.

## Responsibilities and current dependency

| Member | Next concrete work |
|---|---|
| Aldiyar | Check recording quality, coordinate split and label review, run training and model error analysis, and prepare the Docker release |
| Alikhan | Own the backend, model registry, notifications and reliability checks |
| Asylkhan | Own the viewer, label comparison, model error review screen and user studies |
| All three | Record varied episodes, annotate a common sample, resolve disagreement and review one another's PRs |

The trainer is code-complete for a first experiment; real RGB data and independent
evaluation remain necessary. An issue marked Done does not supply model weights.

## 1. Record a small technical pilot

Use one stationary RGB camera. Start with 15–30 second clips at 720p/1080p and
25–30 FPS, with hands, people and one laptop/backpack/suitcase visible. Keep at
least 5 seconds before the relevant first contact and 3 seconds after completion:
the extractor needs about 3 seconds of history, and the longest head is 2 seconds.
These durations are a recording plan, not measured model performance.

Include pickup, completed handover and hard negatives: reaching/touching without
lifting, adjusting a bag, offering an object without transfer, a handshake and
walking past an object. Record normal activity too; isolated positive clips cannot
establish false alerts per hour. First test capture, detection, pose and annotation
on a few clips. That pilot does not replace the collection task's first 100–150
annotated episodes or its larger coverage plan (300 pickup, 300 handover, 600
negatives, 8–12 volunteers and 8–12 hours of normal footage).

Keep a private participant/session register and decide train/validation/test groups
before extracting windows. The helper rejects a session crossing splits; it cannot
detect the same person under a different ID. Keep participants and adjacent clips
from the same recording/session together. Do not cut one long recording into
train/test fragments. Use `continuous` for the dedicated normal-footage set and
keep its role in the evaluation protocol explicit.

For handover, the forecast target is the **receiver's first contact during a
confirmed transfer**. Store giver contact and final transfer completion separately.
If the giver already holds the object when recording starts, their true first
contact is unobserved: record the full action or flag the example for review.
Do not invent a timestamp at frame zero. Follow the
[annotation protocol](annotation-protocol.md) and [event definitions](event-definitions.md).

## 2. Extract one existing video and create its review template

Run from the repository root in an environment with both requirement files:

```bash
python -m pip install -r requirements.txt -r requirements-ml.txt
python -m src.data.aa_prepare_recording /absolute/path/S001_R01.mp4 \
  --dataset-root data/aa --source-id S001_R01 --session-id S001 \
  --split train --data-kind real_rgb --device cpu
```

`--device mps` or `cuda:0` selects an available vision device. This command reads
an existing video; it does not start or record a webcam. Detector and pose use the
same frames and causal extractor as inference. The command produces:

```text
data/aa/manifest.csv              seven-column DIP-53 manifest
data/aa/dataset.json              explicit data kind, horizons and local paths
data/aa/features/S001_R01.jsonl   complete DIP-52 cache
data/aa/tracks/S001_R01.json      tracker output from the same extraction pass
data/aa/labels/S001_R01.json      reviewed:false, empty annotations/track map
data/aa/provenance/S001_R01.json original path, SHA-256, decoder metadata, device
```

All these local outputs, including participant IDs and original paths, stay out
of Git. `/data/`, `/annotations/aa/`, videos, weights and `out/` are ignored.
The source video is read in place. Keep it in the team's approved private storage.
Do not publish a raw dataset or a provenance file containing local paths in a PR.
Existing source IDs/outputs are preserved; use a new ID for a new extraction.

For an explicitly synthetic/public diagnostic, use a separate root with
`--data-kind synthetic_fixture --source public`. Do not mix it with real recordings.

### Check recording quality before labelling (DIP-65)

Run the checker on the same feature and track exports produced for one original.
It can also run without a track report. To check one of the backpack pilot takes:

```bash
python -m src.data.aa_recording_qc --source-id S01_R01 \
  --features data/aa/features/S01_R01.jsonl --tracks data/aa/tracks/S01_R01.json \
  --target-class backpack --out data/aa/qc/S01_R01.json
```

Use the same command with the matching source ID and paths for S01_R04 and
S01_R07. Omit `--target-class` to inspect all target classes configured at extraction.
For older track exports without an embedded source ID, pass the original
`tracks/<source-id>.json` from the same preparation pass.

- **Keep** means the extractor produced at least one ready history for a candidate
  of the selected class **and** the cache contains the complete input window for
  that row. The checker applies the GRU window loader’s row-count and time-span
  checks to the same candidate. At 10 Hz with a 3 s history this takes 30 rows
  spanning at most 3.15 s. A cropped export with a ready flag can therefore
  receive **reshoot**. Inspect the usable source-frame ranges against the intended
  people and moment before accepting the take. Ground truth and observable
  future for each forecast horizon are assessed later during labelling/training.
- Each candidate is identified by object ID, object class and ordered person
  track IDs. The report gives sampled and ready row counts, inclusive original
  frame/time intervals, and counts for each recorded quality flag. `ready_rows`
  and `ready_intervals` report the extractor’s flags. `usable_rows` and
  `usable_intervals` count only input windows reconstructible from the cache.
  `cached_history_issues` explains the difference. A missing
  sampled bucket, a non-ready row or changed candidate identity breaks the interval.
  `poor_visibility` means no usable wrist for at least one participant;
  `possible_id_switch` flags a tracking discontinuity for visual review.
- `target_tracks` describes matching assigned tracks in the optional report.
  `present` with zero candidates distinguishes a tracked object from a missing
  interaction history. `absent_from_tracks` requires an export that covers the
  class with a one-detection minimum; the physical object can still be in the video.
  `unknown` covers missing track evidence, unknown classes or restrictive filters.
- Either completed decision writes a private JSON report and exits 0. Invalid
  inputs (including a partial cache or mismatched source) exit nonzero and
  preserve prior reports. Re-running may refresh a QC report for the same take.
  Preserve the command, report path and reviewer decision in the shot register.

After annotating the original and binding the reviewed label to the extraction's
track IDs, add `--reviewed-labels data/aa/labels/S01_R01.json --horizon-s 1` to
the same command. This verifies each reviewed episode. A positive episode needs
a usable window before contact on the annotated object and actor tracks. A
handover uses receiver contact and requires both actors in the candidate.
Reports retain the exact usable sample times. An unrelated object or ready
history starting at contact cannot satisfy the check. For a reviewed no-event
episode, the existing label format does not carry a contact time. The report
records whole-recording coverage for the annotated tracks. The person reviewing
the clip still establishes whether the movement ended without contact.

## 3. Review timestamps and map annotation IDs to the actual tracks

Inspect the video and the same-pass `tracks/<id>.json` and feature cache. Map the
stable annotation person/object IDs to the integer tracker IDs actually present
in this recording. These are ground-truth associations, never future model inputs.
Retrospective identity corrections must not be inserted into the causal features.

Fill the template's `annotations` array with objects satisfying the
[annotation schema](../schemas/action-anticipation/annotation.schema.json). For
example, a completed pickup annotation has the following shape; **all IDs and
times below are illustrative and must be replaced after watching the recording**:

```json
{
  "source_video_id": "S001_R01",
  "session_id": "S001",
  "reviewed": true,
  "track_ids": {"person_01": 1, "backpack_01": 3},
  "annotations": [{
    "source_video_id": "S001_R01",
    "session_id": "S001",
    "participant_ids": ["person_01"],
    "object_id": "backpack_01",
    "object_category": "backpack",
    "action": "pickup",
    "contact_time": 7.2,
    "receiver_contact_time": null,
    "completion_time": 8.1,
    "visibility": "clear",
    "outcome": "completed",
    "annotation_status": "confirmed"
  }]
}
```

Handover additionally requires `giver_id`, `receiver_id` and
`receiver_contact_time`, with both people in `participant_ids`. A failed offer is
`action=no_event`, `outcome=cancelled` with null event timestamps. Ambiguous
examples stay flagged; do not convert uncertainty to an easy negative.

Set the outer `reviewed` flag to true only after checking the complete recording,
all relevant events and track mappings. Pending templates fail dataset validation
instead of silently turning into negative training windows. Legacy manually
reviewed label files without this flag remain compatible. Ask another member to
check a shared sample before processing the whole batch.

## 4. Build the cache and train after the splits have usable reviewed data

```bash
python -m src.data.aa_build --config data/aa/dataset.json
```

Read the validation errors and `stats.json` before training: check source/session
counts, positives/negatives, unready candidates, masks and ambiguous examples.
Do not proceed when the detector misses the target object or tracking/pose makes
the intended windows unusable. Re-record or review the example.

Create a local copy of `config/aa_gru.example.json` at `data/aa/train.json` and
set `data_config` to `data/aa/dataset.json`. Keep the remaining initial settings
for the first run, then execute:

```bash
python -m src.training.aa_gru --config data/aa/train.json
```

The trainer reads train and validation windows, fits temperatures/thresholds on
validation, compares baselines, and produces `out/aa_gru/<run_id>/` with curves,
results, report and `artifact/{manifest.json,weights.pt}`. Training identity uses
actual train/validation array contents; changing archive timestamps does not
create a new data version. The test NPZ is reserved for independent evaluation.
An existing artifact cannot be overwritten; choose a new model version/output
directory for a deliberate rerun.

`real_rgb` is an explicit provenance declaration, not automatic verification of
the dataset or forecast accuracy. Synthetic/unverified caches export
`purpose=test_fixture`, which production loading rejects. Never edit that flag
to make a diagnostic model appear ready. Independent event-level testing, normal
footage false alerts/hour and calibration evidence still determine usability.

## 5. Hand the artifact to inference and the UI

Alikhan supplies the complete artifact directory plus the run ID, checksum,
private dataset/split version, dependency/vision-weight versions, learning curves,
validation comparison and limitations. Copy the directory to a **new** model ID:

```bash
cp -R out/aa_gru/<run_id>/artifact models/anticipation/action-gru-v1
MOVDET_PROCESSOR=pipeline uvicorn src.backend.app:app --host 127.0.0.1 --port 8000
```

Check `GET /api/anticipation/models`, then run a file/camera request from
[DIP-58](dip-58.md). The runtime validates the manifest, feature configuration,
normalization, model shape and weights checksum. Missing/unready inputs and
expired live horizons remain explicit states.

Asylkhan consumes the implemented
[runtime forecast schema](../schemas/action-anticipation/runtime-forecast.schema.json):
current integer tracker IDs, source observation time and a separate UTC issue
time. A model score is not a verified probability or a confirmed incident.
The older request-oriented forecast proposal is retained for examples and must
not be used to validate current backend output.
