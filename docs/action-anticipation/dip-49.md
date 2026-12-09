# DIP-49: causal per-frame video processing

Issue: [DIP-49](https://movdet-video-analyzer.youtrack.cloud/issue/DIP-49).
Branch: `DIP-49-causal-frame-processing`. Owner: Aldiyar.

## Purpose

A forecast issued at the tenth second may use frames available up to that moment.
Even when processing a completed recording, information from the eleventh second
must not enter the prediction input.

Previously, `track_video` passed the video path to Ultralytics and returned complete
tracks. A track's final class was selected by majority vote over its lifetime,
followed by a final `moving` classification. These results are useful for reports,
but can leak future information when used as action-anticipation features.

The processing boundary is now:

```text
one frame + frame ID + timestamp
    -> YoloFrameProcessor.process()
    -> immutable FrameObservation
        -> future pose/interaction features (DIP-52)
        -> TrackAccumulator -> motion_filter -> crops/clips -> JSON/CSV
```

The future camera worker can call the same `process()` method. RTSP connections,
reconnection and frame queues are implemented in DIP-56.

## Responsibilities

| File | Responsibility |
|---|---|
| `src/vision/frame_processing.py` | Sequential decoding, timestamps, one YOLO/tracker instance per source, observations and cancellation |
| `src/vision/detector_tracker.py` | File adapter, observation callbacks, legacy track accumulation, CLI and JSONL output |
| `src/vision/pipeline.py` | Delivery of observations before motion classification and artifact extraction |
| `src/backend/jobs.py` | Mapping processing cancellation to the `cancelled` job state |
| `tests/test_frame_processing.py` | Causality, clocks, cancellation, decoder cleanup, stationary objects and API compatibility |

## Observation contract

This is the proposed DIP-49 observation contract. Alikhan reviews and records it
in DIP-47 with the annotation protocol. Forecasts have a separate contract.

```json
{
  "source_id": "session-001",
  "frame_id": 1,
  "timestamp_s": 0.1,
  "timestamp_source": "pts",
  "width": 1280,
  "height": 720,
  "detections": [
    {
      "track_id": 7,
      "class": "backpack",
      "confidence": 0.87,
      "box_xyxy": [100.0, 200.0, 220.0, 340.0]
    }
  ]
}
```

- Frame IDs start at 0. IDs and timestamps must strictly increase within a
  processor session; skipped frames are allowed.
- `timestamp_s` is the frame time in seconds, not inference completion time.
  File input prefers current-frame presentation timestamps. If those are unusable,
  it tries `frame_id / fps` and marks the approximation as `timestamp_source="fps"`.
  If neither clock yields increasing timestamps, processing fails explicitly.
- A camera caller provides elapsed capture time on a monotonic session clock and
  an appropriate `timestamp_source`. This is not a hardware camera timestamp or
  a measurement of network transport latency.
- `box_xyxy` means `[left, top, right, bottom]` in original-frame pixels. The
  existing HTTP API still returns `[frame, x, y, width, height]`.
- `track_id=null` means a detection exists but is not associated with a confirmed
  track. Do not invent an ID or interpret this as an absent object. Such detections
  are not yet included in the legacy track report.
- Empty `detections` is a valid observation; its frame and timestamp are retained.
- Stationary objects and short tracks reach consumers immediately. Final `moving`
  labels, `last_frame`, whole-track class votes and complete histories are absent.
- Observations and nested detection tuples are immutable. Processing later frames
  does not rewrite earlier observations. Use `to_dict()` for JSON serialization.

## Run

From the repository root, using Python 3.11 or 3.12:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pip install -r requirements-ml.txt

python -m src.vision.detector_tracker path/to/video.mp4 \
  --model yolo11n.pt --device cpu \
  --classes person backpack suitcase laptop \
  --out out/dip-49/tracks.json \
  --observations out/dip-49/observations.jsonl

python -m pytest -q
```

Windows activation: `.venv\Scripts\activate`. Weights must be downloaded before
first use; processing runs locally once they are available.

`observations.jsonl` contains one JSON record per processed frame. `tracks.json`
retains the existing result format. A JSONL file left after an error/interruption
is partial output and must not be presented as a completed result.

Subscribe to observations from Python:

```python
from src.vision.pipeline import run_pipeline

def consume(observation):
    print(observation.frame_id, observation.timestamp_s, observation.detections)

result = run_pipeline(
    "video.mp4", "out/job1",
    {"backend": "yolo", "classes": ["person", "backpack", "suitcase", "laptop"]},
    on_observation=consume,
)
```

The callback runs synchronously before the next frame is read. It receives
metadata and detections. Pixels are available inside `YoloFrameProcessor.process()`;
DIP-52 should evaluate pose on that same current frame rather than consume results
computed from the whole recording.

The camera worker uses the same processor:

```python
from src.vision.frame_processing import YoloFrameProcessor

processor = YoloFrameProcessor("camera-1/session-001", classes=["person", "backpack"])
# Inside the capture loop, using actual current-frame IDs/timestamps:
observation = processor.process(
    bgr_frame, frame_id=frame_id,
    timestamp_s=capture_elapsed_s, timestamp_source="capture_monotonic",
)
```

Each processor belongs to one session. Create a new instance for another video,
backward seeking, or a reconnection that starts a new time origin. Do not share
one processor between cameras or concurrent jobs.

## Acceptance checks

1. Every decoded frame produces an observation, timestamps increase, and selected
   objects remain visible to consumers before movement starts.
2. Two recordings with the same prefix and different futures produce identical
   prefix observations. The automated test also changes the video duration.
3. Cancellation raises `ProcessingCancelled`, the worker records `cancelled`,
   the decoder is released, and successful completion is not published.
4. Missing/invalid files, unusable clocks and consumer errors preserve an explicit
   failure reason and release resources.
5. `/tracks`, `moving_only`, crops/clips and JSON/CSV retain their existing format.
   MOG2 remains the batch motion baseline; anticipation observations require YOLO.
6. Attach a real-weight integration check to the PR. A controlled detector tests
   application logic; it does not measure YOLO detection quality.
7. Review the contract in DIP-47 and obtain another team member's PR review.

Actual check results: [DIP-49 verification](../evidence/dip-49-verification.md).
Team handoffs and starter prompts: [team-start.md](team-start.md).

## Defense explanation

"I separated current camera observations from the final report. The processor
receives one frame, retains tracker state from the past and immediately emits
objects with IDs and timestamps. The future anticipation model consumes these
observations. Separate consumers build complete tracks, motion labels and clips.
We test for future leakage by replacing a video's continuation and comparing its
shared prefix."

Sequential `model.track(frame, persist=True)` calls follow the
[official Ultralytics example](https://docs.ultralytics.com/modes/track/#persisting-tracks-loop).
