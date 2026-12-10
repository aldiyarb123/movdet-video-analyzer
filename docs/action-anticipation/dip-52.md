# DIP-52: human pose and interaction features

Issue: [DIP-52](https://movdet-video-analyzer.youtrack.cloud/issue/DIP-52).
Branch: `DIP-52-pose-interaction-features`. Owner: Aldiyar.
This branch builds on DIP-49 while its PR is under review. Review/merge DIP-49
first; the DIP-52 PR contains the subsequent feature changes.

## Behavior

Each selected frame passes through the same path for video files and camera input:

```text
current BGR frame -> YOLO detector/ByteTrack -> FrameObservation
                 -> YOLO11n-pose -> current pose/track association
                 -> InteractionFeatureExtractor -> FeatureFrame
                                              -> bounded FeatureWindow
```

The detector still processes every frame. Pose/features use the first available
frame in each 10 Hz sampling bucket. At low input FPS, frames are never invented.
Actual timestamps and time differences are retained. Motion filtering and final
track statistics remain downstream of this path, including for stationary objects.

Use one processor/extractor per source session. A new camera connection with a new
clock origin needs a new instance. Source changes and backwards time are rejected.

## Model and association

`YoloPoseEstimator` runs `yolo11n-pose.pt` on one image and expects 17 COCO
keypoints with confidence. Pose boxes are matched to current tracked person boxes
using mutual-best IoU, a minimum IoU and a separation margin. This deliberately
rejects ambiguous matches instead of assigning the same pose to two people.
Coordinates are in the original frame, before frontend scaling.

The adapter follows the official [YOLO11 model names](https://docs.ultralytics.com/models/yolo11/)
and [pose results interface](https://docs.ultralytics.com/tasks/pose/#results-output).
Wrists use COCO indices 9 and 10. Weights download on first use; subsequent runs
can use the downloaded files locally.

## Stable feature contract

Version: **`interaction-v1`**, **149 float features** in the exact order published
in [feature-contract-v1.json](feature-contract-v1.json) and `FEATURE_NAMES`.
Every row has an equally sized boolean `mask`. `false` means unavailable; its
value is zero. A genuine zero distance or zero velocity has `mask=true`.

| Group | Values and units |
|---|---|
| Object | Centre/size divided by frame width/height; centre velocity per second; detector confidence; current presence |
| Object class | One-hot laptop/backpack/suitcase/other, using the current class |
| Each person slot | The same box/motion fields; 17 keypoints with normalized x/y and confidence |
| Each wrist | Distance to the object rectangle divided by image diagonal; closing speed in diagonals/s, positive when approaching |
| Person relative to object | Centre offset divided by frame width/height and relative centre velocity per second |
| Timing/context | Actual sample delta in seconds; candidate age; whether the candidate has a second participant slot |

The distance is 2D proximity to a rectangle; it does not establish physical contact.
Low-confidence/out-of-frame keypoint coordinates and derived distances are masked.
Their reported confidence is retained when a pose exists. Missing poses have
missing confidence masks as well. No learned mean/std is computed here.

Candidates are one person + one object, or two people + one object. Select nearby
participants using current wrists, with current box centres as a fallback.
Rank deterministically, limit people per object and cap candidate count. IDs are
metadata and history keys; they are not numerical input features.

`person_a`/`person_b` are ordered by their current tracker IDs. They do not mean
giver/receiver. Assigning future roles or replacing IDs using annotations would
leak information. The training loader can augment person-slot order consistently.

## History and data quality

Defaults: about 3 seconds, at most 30 rows per candidate, 64 candidates and 128
cached tracks. Old tracks/candidates expire; capacity limits are configurable and
reported explicitly. Inactive candidates may briefly emit masked rows to expose
loss of a participant/object. They cannot be marked ready for prediction.

`extractor.window(key)` returns an immutable, fixed-length snapshot with left
padding, masks, original frame IDs/timestamps and a `ready` flag. Padding timestamps
are `None`. The sampling grid allows input-frame jitter, so a full window need not
span exactly 2.9 seconds. Sparse observations stay unavailable rather than being
interpolated to the requested rate.

Important quality flags:

- `warmup`, then `sparse_history` if a sufficiently populated window cannot form.
- `missing_detection`, `missing_pose`, `ambiguous_pose_match`, `poor_visibility`.
- `possible_id_switch`: a new ID overlaps a recently lost same-class track, or
  an existing ID jumps implausibly/changes class. Affected histories reset.
- `identity_history`: a suspected discontinuity remains in the current window.
- `time_gap`, `resolution_change`: clear motion/history state and start again.
- `inactive_candidate`, `unassociated_detection`, `track_limit`, `candidate_limit`.

ID-switch detection is a geometric warning, not identity recognition. It cannot
detect every switch during crossings and does not repair IDs. Model consumers must
respect `ready` and missing-data masks. No-event and insufficient-data are distinct.

## Run on a file

Install `requirements.txt` and `requirements-ml.txt` as described in DIP-49.

```bash
python -m src.vision.detector_tracker path/to/video.mp4 \
  --classes person laptop backpack suitcase --device cpu \
  --source-id session-001 \
  --features-out out/session-001/features.jsonl \
  --observations out/session-001/observations.jsonl \
  --out out/session-001/tracks.json
```

The cache contains a `schema` record, sampled `frame` records and a final
`{"record_type":"end","complete":true,...}` record. Failure/cancellation leaves
a partial file without the end record. Training must not accept it as complete.
Frame records contain pose associations, candidate values/masks and quality flags;
they do not repeatedly store all 30 historical rows. Build offline windows from
these rows and their original timestamps.

## Use the same extractor for training and inference

```python
from src.vision.frame_processing import YoloFrameProcessor
from src.vision.pose_features import PoseFeatureProcessor

detector = YoloFrameProcessor("session-001", classes=["person", "backpack"])
features = PoseFeatureProcessor(device="cpu")

# Inside either a file or a camera loop; image is the SAME current BGR frame.
observation = detector.process(image, frame_id=frame_id, timestamp_s=capture_time_s)
frame = features.process(image, observation)
if frame is not None:
    for candidate in frame.candidates:
        window = features.extractor.window(candidate.key)
        values, mask = window.as_arrays()
        # Save rows for training, or pass ready windows to the future model.
```

`track_video(..., on_features=callback)` and `run_pipeline(..., on_features=callback)`
provide the same sampled records before the next frame is read. Opt-in settings
`features.enabled=true` also save `features.jsonl` from `run_pipeline`.

## API

Run `MOVDET_PROCESSOR=pipeline uvicorn src.backend.app:app`. Create a video job
with settings such as:

```json
{
  "classes": ["person", "backpack", "laptop", "suitcase"],
  "features": {"enabled": true, "sample_hz": 10, "history_s": 3}
}
```

After the job is `done`, download `GET /api/jobs/{id}/features` as NDJSON.
Disabled/unavailable caches return 404; unfinished/failed jobs return 409.
MOG2, the stub processor, missing person/target selections and invalid settings
are rejected explicitly for feature extraction. Existing jobs default to features
disabled and preserve their track/report behavior. See the regenerated OpenAPI.

## Handoff to Alikhan: DIP-53 / DIP-57

1. Read the schema header and validate version, ordered feature names, configuration,
   pose weights and dependency versions before mixing caches. Record weight hashes
   in the data/training manifest.
2. Split original recordings by people/sessions before windows. Fit learned
   normalization only on train, using masks to exclude missing measurements.
3. Retain timestamps, masks and quality. Respect candidate membership at issue
   time; do not supply future IDs or future giver/receiver roles as input.
4. For a confirmed handover, the target contact time is the receiver's first
   contact. Record completion separately; a touch without transfer is incomplete.
   Future video may establish ground truth, never the feature vector.
5. Save `interaction-v1`, ordered fields, sampler/history config, class vocabulary,
   normalization and model versions with the trained artifact for DIP-58.

Actual checks and limitations: [DIP-52 verification](../evidence/dip-52-verification.md).

## Defense explanation

"I added a current-frame pose model and matched its people to existing tracker IDs.
For each nearby person/object interaction I compute normalized geometry, motion,
wrist distances and visibility masks. The same causal extractor builds bounded
histories for training and live inference. Missing data and suspected ID changes
have explicit quality states. Replacing a recording's future does not change its
earlier features. Action prediction is added by the subsequent trained model."
