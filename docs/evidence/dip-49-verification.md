# DIP-49 verification

Base commit: `6cedb1e` (`origin/main` when the branch was created).
Branch: `DIP-49-causal-frame-processing`.

## Automated checks

Command: `python -m pytest -q` from the repository root.

Result: **93 passed, 1 skipped** (43.35 s). The skipped existing detector
integration test requires Ultralytics and weights in the test environment.
Real weights were checked separately below. One dependency deprecation warning
from Starlette's httpx-based TestClient was emitted; there were no test failures.

Environment: Python 3.12.10, pytest 9.2.0, FastAPI 0.166.0, NumPy 2.5.4,
OpenCV (`opencv-python`) 5.0.0.93. The local tests used the available regular
OpenCV wheel; CI installs `opencv-python-headless` from `requirements.txt`.

The new tests exercise:

- Equal observations for the shared prefix of videos with different futures
  **and different durations**. Future class votes in the report do change, while
  the earlier observations remain unchanged.
- A callback running before the next decoder read; short and stationary
  detections reaching it even if the report's min-detections filter drops them.
- Explicit `track_id=None`, empty scenes, monotonic frame IDs/timestamps,
  current PTS, marked FPS fallback, and failure when no valid clock exists.
- Cancellation before the first frame and during processing; decoder cleanup
  on cancellation and consumer errors; rejection of invalid input before loading
  a model; cancellation reaching the API worker as `cancelled`.
- The full pipeline and HTTP API with a controlled stateful detector: unchanged
  box coordinates, `moving_only`, stationary objects, crops, clips and JSON/CSV.
- All existing baseline, tracking, extraction, API, dataset and export tests.

The direct script entry point was also checked with:
`python src/vision/detector_tracker.py --help`.

## Real YOLO/ByteTrack integration check

Used cached official `yolo11n.pt`, ByteTrack, confidence 0.35 and CPU.
Versions: Ultralytics 8.4.184, PyTorch 2.14.1, OpenCV 5.0.0.93,
NumPy 2.5.4, lap 0.5.13.

Input: the local generated `bus-pan.mp4` fixture from the earlier DIP-5 checks:
24 frames, 640×480, 12 FPS. It is a synthetic pan of the public Ultralytics
`bus.jpg` sample, not surveillance footage or a model-quality benchmark.
Generated video and model weights are excluded from Git.

| Check | Observed result |
|---|---|
| Tracking CLI | 24 processed frames, 4 tracks: 3 people and 1 bus |
| `--observations` | 24 JSONL records; increasing timestamps |
| Full YOLO pipeline | 4 tracks, 15 crop files, 3 clip files, JSON/CSV reports |
| Future replacement with real weights | First 6 observations identical across two 12-frame runs; replacing the remaining frames with black images changes only the later observations |

The CLI reported 6.35 processing FPS in this short CPU run, including setup and
warmup. This is not a steady-state live-camera throughput or latency claim.

Input SHA-256:
`530b8df46d13f3c3057a28a3d4d695db6628930dd6ccb8f18dc156a19dc6d35b`.

Weights SHA-256:
`0ebbc80d4a7680d14987a577cd21342b65ecfd94632bd9a8da63ae6417644ee1`.

Local generated outputs: `out/dip-49-smoke/tracks.json`,
`out/dip-49-smoke/observations.jsonl`, `out/dip-49-smoke/pipeline/`,
`out/dip-49-smoke/verification.json` (ignored by Git).

To repeat the CLI/pipeline checks with a short local video and installed ML dependencies:

```bash
python -m src.vision.detector_tracker path/to/video.mp4 \
  --model yolo11n.pt --device cpu \
  --out out/dip-49-smoke/tracks.json \
  --observations out/dip-49-smoke/observations.jsonl
python -m src.vision.pipeline path/to/video.mp4 --out out/dip-49-smoke/pipeline
```

To repeat the real-weight shared-prefix check with that same video:

```python
import numpy as np
from src.vision.frame_processing import VideoFrames, YoloFrameProcessor

with VideoFrames("path/to/video.mp4") as reader:
    frames = [reader.read() for _ in range(12)]
assert all(frame is not None for frame in frames), "Use a video with at least 12 frames"

def collect(replace_future):
    processor = YoloFrameProcessor("prefix-check", model="yolo11n.pt", device="cpu")
    out = []
    for frame in frames:
        image = np.zeros_like(frame.image) if replace_future and frame.frame_id >= 6 else frame.image
        out.append(processor.process(
            image, frame_id=frame.frame_id, timestamp_s=frame.timestamp_s,
            timestamp_source=frame.timestamp_source,
        ).to_dict())
    return out

original, replaced = collect(False), collect(True)
assert original[:6] == replaced[:6]
# Choose a clip with detected objects after frame 5 to exercise the changed future.
assert original[6:] != replaced[6:]
```

## Review boundary

These checks verify the new frame-processing boundary and compatibility. They do
not measure action prediction: pose features, GRU training, camera reconnection,
alerts and independent action-quality evaluation have their own tasks. The
observation contract still needs team review in DIP-47, and this branch needs
another member's PR review before merge under `CONTRIBUTING.md`.
