"""DIP-79: latency benchmark statistics, matched input, alert timing and outputs (no GPU, no network)."""
from __future__ import annotations

import inspect
import json
import time
from pathlib import Path

import jsonschema
import numpy as np
import pytest

import src.evaluation.latency_benchmark as lb
from src.evaluation.latency_benchmark import SourceFrame, benchmark, device_result, run_device, summarize

from anticipation_helpers import metadata, write_manifest
from test_alerts import forecast

ROOT = Path(__file__).resolve().parents[1]
FPS = 10.0


class FakeClock:
    """Monotonic fake: advances only when the test says so; sleep() moves it forward."""

    def __init__(self):
        self.now = 1000.0
        self.calls = 0

    def __call__(self):
        self.calls += 1
        return self.now

    def sleep(self, seconds):
        assert seconds >= 0
        self.now += seconds


def source(n=10, image=None):
    image = image if image is not None else np.zeros((48, 64, 3), np.uint8)
    return lambda: iter(SourceFrame(i, i * 3, round(i * 0.1, 3), image) for i in range(n))


class FakePipeline:
    """Stands in for CameraPipeline: advances the clock by ``cost_s`` and emits given forecasts."""

    def __init__(self, device, clock, cost_s=0.04, forecasts=None, log=None):
        self.device, self.clock, self.cost_s = device, clock, cost_s
        self.forecasts, self.log = forecasts or (lambda frame: []), log

    def process(self, frame):
        if self.log is not None:
            self.log.append((self.device, frame.frame_id, frame.timestamp_s, frame.captured_monotonic))
        self.clock.now += self.cost_s
        return {"forecasts": self.forecasts(frame),
                "stage_ms": {"detect_track_ms": 30.0, "pose_features_ms": 8.0, "forecast_ms": 2.0}}


def scored(frame, device="cpu", **changes):
    record = forecast(frame.timestamp_s, source=f"latency-{device}", frame=frame.frame_id, **changes)
    return record


@pytest.fixture
def models(tmp_path):
    root = tmp_path / "models"
    write_manifest(root / "fixture", metadata())  # purpose=test_fixture -> diagnostic run
    return root


def run(tmp_path, models, devices=("cpu", "mps"), *, n=10, warmup=2, forecasts=None, log=None, cost=0.04, **kwargs):
    clock = FakeClock()
    target, result = benchmark(
        tmp_path / "clip.mp4", list(devices), fps=FPS, frames=n, warmup=warmup, models_root=models,
        model_id="fixture", allow_test_fixture=True, out=tmp_path / "out", frame_source=source(n),
        pipeline_factory=lambda device: FakePipeline(device, clock, cost, forecasts, log),
        clock=clock, sleep=clock.sleep, device_check=kwargs.pop("device_check", lambda device: None), **kwargs)
    return target, result, clock


# ---- statistics ----------------------------------------------------------------------------
@pytest.mark.parametrize("values,median,p95", [
    ([5.0], 5.0, 5.0),
    ([1.0, 2.0], 1.5, 2.0),
    ([3.0, 3.0, 3.0, 3.0], 3.0, 3.0),                     # ties
    ([1.0, 2.0, 2.0, 9.0], 2.0, 9.0),
    (list(range(1, 21)), 10.5, 19),                       # nearest rank: 19th of 20
    (list(range(1, 101)), 50.5, 95),
])
def test_median_and_nearest_rank_p95(values, median, p95):
    result = summarize(values)
    assert result["count"] == len(values) and result["median"] == median and result["p95"] == p95
    assert result["max"] == max(values)


def test_empty_sample_has_no_statistics():
    assert summarize([]) == {"count": 0, "mean": None, "median": None, "p95": None, "max": None}


# ---- runner --------------------------------------------------------------------------------
def test_timestamps_use_the_injected_monotonic_clock():
    assert inspect.signature(run_device).parameters["clock"].default is time.monotonic
    clock = FakeClock()
    records = run_device("cpu", source(3), lambda d: FakePipeline(d, clock, 0.025, lambda f: [scored(f)]),
                         fps=FPS, clock=clock, sleep=clock.sleep)
    assert [r.forecast_ms for r in records] == pytest.approx([25.0, 25.0, 25.0])
    assert [r.arrival - records[0].arrival for r in records] == pytest.approx([0.0, 0.1, 0.2])  # paced at 10 FPS
    assert not any(r.late for r in records) and clock.calls > 0


def test_warmup_is_excluded_and_sample_sizes_are_reported():
    clock = FakeClock()
    records = run_device("cpu", source(10), lambda d: FakePipeline(d, clock, 0.02, lambda f: [scored(f)]),
                         fps=FPS, clock=clock, sleep=clock.sleep)
    records[0].forecast_ms = 9999.0  # a slow first (warm-up) frame must not affect the statistics
    result = device_result("cpu", records, warmup=3, fps=FPS)
    assert result["frames"] == {"replayed": 10, "history_fill": 0, "warmup": 3, "measured": 7, "late": 0, "dropped": 0}
    assert result["frame_to_forecast_ms"]["count"] == 7 and result["frame_to_forecast_ms"]["max"] == pytest.approx(20.0)
    assert result["stage_samples"]["detect_track_ms"] == 7 and result["stage_median_ms"]["detect_track_ms"] == 30.0
    assert result["processing_fps"] == pytest.approx(7 / 0.62)   # paced: 6 intervals + last frame
    assert result["capacity_fps"] == pytest.approx(50.0)        # 20 ms busy per frame


def test_warmup_starts_at_the_first_forecast_after_history_fill():
    clock = FakeClock()
    forecasts = lambda f: [scored(f)] if f.frame_id >= 12 else []   # index 4: feature history is full
    records = run_device("cpu", source(12), lambda d: FakePipeline(d, clock, 0.02, forecasts),
                         fps=FPS, clock=clock, sleep=clock.sleep)
    records[4].forecast_ms = 800.0  # first GRU call (e.g. MPS kernel compilation) is warm-up
    result = device_result("cpu", records, warmup=2, fps=FPS)
    assert result["frames"]["history_fill"] == 4 and result["frames"]["warmup"] == 2
    assert result["frames"]["measured"] == 6 and result["frame_to_forecast_ms"]["max"] == pytest.approx(20.0)


def test_slow_device_reports_late_frames():
    clock = FakeClock()
    records = run_device("cpu", source(5), lambda d: FakePipeline(d, clock, 0.25), fps=FPS, clock=clock, sleep=clock.sleep)
    result = device_result("cpu", records, warmup=0, fps=FPS)
    assert result["frames"]["late"] == 4  # 250 ms per frame: frames 1..4 arrive > 100 ms after their slot
    assert result["frame_to_forecast_ms"]["count"] == 0  # no forecasts -> empty sample, not zeros


def test_matched_input_every_device_gets_identical_frames(tmp_path, models):
    log = []
    _, result, _ = run(tmp_path, models, ("cpu", "mps"), log=log)
    cpu = [(f, t) for d, f, t, _ in log if d == "cpu"]
    mps = [(f, t) for d, f, t, _ in log if d == "mps"]
    assert cpu == mps and len(cpu) == 10
    assert result["matched_input"] is True
    assert len({r["input_digest"] for r in result["results"]}) == 1


def test_unavailable_device_is_reported_as_skipped(tmp_path, models):
    check = lambda device: ("device_unavailable", "The requested GRU device is unavailable.") if device == "cuda:0" else None
    target, result, _ = run(tmp_path, models, ("cpu", "cuda:0"), device_check=check)
    skipped = result["results"][1]
    assert skipped == {"device": "cuda:0", "status": "skipped", "reason": "device_unavailable",
                       "message": "The requested GRU device is unavailable."}
    assert "skipped: `device_unavailable`" in (target / "report.md").read_text()


def test_real_device_check_reports_a_reason_for_missing_cuda():
    torch = pytest.importorskip("torch")
    if torch.cuda.is_available():
        pytest.skip("CUDA is available on this machine")
    assert lb.device_unavailable("cuda:0")[0] == "device_unavailable"


def test_alert_latency_counts_only_new_alerts_and_excludes_telegram(tmp_path, models, monkeypatch):
    calls = []
    monkeypatch.setattr("src.backend.telegram.TelegramNotifier.submit", lambda *a, **k: calls.append(a))
    # One alert group: forecasts on frames 3..6 for the same object/person/action (grouping window 1 s).
    forecasts = lambda frame: [scored(frame)] if 3 <= frame.frame_id // 3 <= 6 else []  # source frame_id = 3 * index
    _, result, _ = run(tmp_path, models, ("cpu",), forecasts=forecasts, cost=0.04, warmup=0)
    cpu = result["results"][0]
    assert cpu["alerts"]["created"] == 1 and cpu["alerts"]["grouped_forecasts"] == 3
    assert cpu["frame_to_alert_ms"]["count"] == 1
    assert cpu["frame_to_alert_ms"]["median"] == pytest.approx(40.0)  # processing only; no Telegram time
    assert cpu["frame_to_forecast_ms"]["count"] == 4
    assert calls == []  # the benchmark's alert session has no notifier


def test_results_json_records_run_metadata_and_diagnostic_flag(tmp_path, models):
    target, result, _ = run(tmp_path, models, ("cpu",), forecasts=lambda f: [scored(f)])
    saved = json.loads((target / "results.json").read_text())
    assert saved == json.loads(json.dumps(result))
    for key in ("cpu", "cpu_cores", "ram_gb", "os", "python", "torch", "ultralytics", "opencv", "gpu"):
        assert key in saved["hardware"]
    assert saved["model"]["model_id"] == "fixture" and saved["model"]["model_version"] == "synthetic-fixture-v1"
    assert len(saved["model"]["weights_sha256"]) == 64 and saved["model"]["artifact_purpose"] == "test_fixture"
    assert saved["diagnostic"] is True and saved["note"] == lb.DIAGNOSTIC_NOTE
    assert lb.DIAGNOSTIC_NOTE in (target / "report.md").read_text()
    assert saved["settings"]["warmup"] == 2 and saved["settings"]["fps"] == FPS
    assert saved["settings"]["analysis"]["anticipation"]["model_id"] == "fixture"
    assert saved["results"][0]["frame_to_forecast_ms"]["count"] == 8
    assert saved["input"]["replayed_frames"] == 10 and "commit" in saved["git"]


def test_trained_artifact_is_not_marked_diagnostic(tmp_path):
    root = tmp_path / "models"
    write_manifest(root / "trained", {**metadata(), "purpose": "trained"})
    clock = FakeClock()
    _, result = benchmark(tmp_path / "clip.mp4", ["cpu"], fps=FPS, frames=4, warmup=1, models_root=root,
                          model_id="trained", out=tmp_path / "out", frame_source=source(4),
                          pipeline_factory=lambda d: FakePipeline(d, clock), clock=clock, sleep=clock.sleep,
                          device_check=lambda d: None)
    assert result["diagnostic"] is False and result["note"] is None


def test_outputs_contain_aggregates_and_ids_only(tmp_path, models, monkeypatch):
    image = np.full((48, 64, 3), 173, np.uint8)
    work_dirs, mkdtemp = [], lb.tempfile.mkdtemp
    monkeypatch.setattr(lb.tempfile, "mkdtemp", lambda **kw: work_dirs.append(mkdtemp(**kw)) or work_dirs[-1])
    clock = FakeClock()
    target, _ = benchmark(tmp_path / "clip.mp4", ["cpu"], fps=FPS, frames=6, warmup=1, models_root=models,
                          model_id="fixture", allow_test_fixture=True, out=tmp_path / "out",
                          frame_source=source(6, image), latency_records=True,
                          pipeline_factory=lambda d: FakePipeline(d, clock, 0.03, lambda f: [scored(f)]),
                          clock=clock, sleep=clock.sleep, device_check=lambda d: None)
    assert sorted(p.name for p in target.iterdir()) == ["latency-cpu.jsonl", "report.md", "results.json"]
    for path in target.iterdir():
        text = path.read_text()
        assert len(text) < 60_000 and "jpeg" not in text.lower() and "base64" not in text
        assert image.tobytes()[:32] not in path.read_bytes()
    schema = json.loads((ROOT / "docs/schemas/action-anticipation/latency-measurement.schema.json").read_text())
    rows = [json.loads(line) for line in (target / "latency-cpu.jsonl").read_text().splitlines()]
    assert len(rows) == 5 and all(r["system_latency_ms"] == pytest.approx(30.0) for r in rows)
    for row in rows:
        jsonschema.validate(row, schema)
    assert work_dirs and not Path(work_dirs[0]).exists()  # temporary alert DB/evidence removed


# ---- real pipeline (PyTorch GRU, fake detector/pose) ---------------------------------------
def test_real_camera_pipeline_with_diagnostic_gru_produces_forecasts_and_alerts(tmp_path, monkeypatch):
    pytest.importorskip("torch")
    pytest.importorskip("imageio_ffmpeg")
    from dataclasses import replace

    from test_interaction_features import poses, scene

    class Detector:
        def __init__(self, source_id, *args, **kwargs):
            self.source_id = source_id

        def process(self, image, *, frame_id, timestamp_s, timestamp_source):
            return replace(scene(timestamp_s, frame_id=frame_id), source_id=self.source_id,
                           timestamp_source=timestamp_source)

    class Pose:
        def __init__(self, *args, **kwargs):
            pass

        def process(self, image):
            return poses()

    monkeypatch.setattr("src.vision.live_capture.YoloFrameProcessor", Detector)
    monkeypatch.setattr("src.vision.pose_features.YoloPoseEstimator", Pose)
    image = np.zeros((100, 200, 3), np.uint8)
    frames = lambda: iter(SourceFrame(i, i, round(i * 0.1, 3), image) for i in range(60))
    target, result = benchmark(tmp_path / "synthetic.mp4", ["cpu"], fps=FPS, frames=60, warmup=10,
                               models_root=None, diagnostic=True, out=tmp_path / "out", frame_source=frames,
                               classes=("person", "backpack"), sleep=lambda s: None, device_check=lambda d: None)
    cpu = result["results"][0]
    assert result["diagnostic"] is True and result["model"]["model_version"] == "diagnostic-latency-v1"
    assert result["model"]["architecture"]["hidden_size"] == 128  # same compute as the default GRU
    assert cpu["frame_to_forecast_ms"]["count"] > 0 and cpu["frame_to_forecast_ms"]["median"] > 0
    assert cpu["stage_median_ms"]["gru_inference_ms"] is not None
    assert cpu["stage_median_ms"]["detect_track_ms"] is not None and cpu["stage_median_ms"]["alert_ms"] is not None
    assert cpu["alerts"]["created"] + cpu["alerts"]["created_during_warmup"] >= 1
    assert cpu["frame_to_alert_ms"]["count"] == cpu["alerts"]["created"]
    assert cpu["forecasts"]["latency_exceeds_horizon_share"] is not None
