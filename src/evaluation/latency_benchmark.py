"""DIP-79: frame-to-forecast and frame-to-alert latency on CPU and GPU with matched input.

python -m src.evaluation.latency_benchmark --video clip.mp4 --devices cpu,mps --fps 10 \
    --frames 600 --warmup 30 --model-id action-gru-v1 --out out/latency
python -m src.evaluation.latency_benchmark --video clip.mp4 --devices cpu,mps --diagnostic-model

The same video is replayed as a fixed-rate source for every device: identical frames, order,
timestamps and settings; only the device changes. Three timestamps per frame on ONE monotonic clock:
frame_arrival (frame decoded and due), forecast_issued (CameraPipeline returned the DIP-58 forecast)
and alert_created (AlertStore.ingest created a NEW alert). Outputs are aggregates and IDs only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from importlib import metadata as package_metadata
from pathlib import Path
from typing import Callable, Iterable, Iterator

import numpy as np

from src.backend.cameras import percentile95  # nearest-rank p95, the same as the DIP-56 camera metrics

ROOT = Path(__file__).resolve().parents[2]
DIAGNOSTIC_NOTE = "diagnostic weights: latency only, no quality claim"
DEVICES = ("cpu", "mps", "cuda:0")
STAGES = ("decode_ms", "detect_track_ms", "pose_features_ms", "forecast_ms", "gru_forward_ms",
          "gru_inference_ms", "alert_ms")


def summarize(values) -> dict:
    values = [float(v) for v in values]
    if not values:
        return {"count": 0, "mean": None, "median": None, "p95": None, "max": None}
    return {"count": len(values), "mean": statistics.fmean(values), "median": statistics.median(values),
            "p95": percentile95(values), "max": max(values)}


# ---- matched input -------------------------------------------------------------------------
@dataclass(frozen=True)
class SourceFrame:
    index: int          # position in the replayed sequence (0..N-1)
    frame_id: int       # decoder frame index in the video
    timestamp_s: float  # source-video time
    image: np.ndarray


def replay_frames(video, fps: float, limit: int) -> Iterator[SourceFrame]:
    """Deterministic fixed-rate selection: the first frame at or after each 1/fps tick."""
    from src.vision.frame_processing import VideoFrames

    with VideoFrames(video) as frames:
        next_tick, index = None, 0
        while index < limit:
            frame = frames.read()
            if frame is None:
                return
            if next_tick is None:
                next_tick = frame.timestamp_s
            if frame.timestamp_s + 1e-6 < next_tick:
                continue
            yield SourceFrame(index, frame.frame_id, frame.timestamp_s, frame.image)
            index += 1
            next_tick += 1.0 / fps


def input_digest(pairs: Iterable[tuple[int, float]]) -> str:
    return hashlib.sha256(json.dumps([[i, round(t, 6)] for i, t in pairs]).encode()).hexdigest()


# ---- one device ----------------------------------------------------------------------------
@dataclass
class FrameRecord:
    index: int
    frame_id: int
    timestamp_s: float
    late: bool
    busy_ms: float
    stages: dict
    arrival: float = 0.0                      # clock value of frame_arrival (not written to outputs)
    done: float = 0.0                         # clock value when forecast + alert work finished
    forecast_ms: float | None = None          # forecast_issued - frame_arrival
    scored_forecasts: int = 0
    exceeds_horizon: int = 0
    alert_ms: list = field(default_factory=list)  # alert_created - frame_arrival, new alerts only
    grouped: int = 0
    forecast_ids: list = field(default_factory=list)


def run_device(device, frames: Callable[[], Iterator[SourceFrame]], pipeline_factory, alert_factory=None, *,
               fps: float, clock=time.monotonic, sleep=time.sleep, now_iso=None) -> list[FrameRecord]:
    """Replay ``frames()`` at ``fps`` through one pipeline; returns per-frame timing records.

    ``pipeline_factory(device)`` -> object with ``process(CapturedFrame) -> packet`` (CameraPipeline).
    ``alert_factory(device, on_ingest)`` -> AlertSession without a Telegram notifier, or None.
    """
    from src.vision.live_capture import CapturedFrame

    pipeline = pipeline_factory(device)
    current: dict = {}

    def on_ingest(record, result):
        created_at = clock()  # right after AlertStore.ingest returned, before clip buffering
        if result["created"]:
            current["record"].alert_ms.append((created_at - current["arrival"]) * 1000)
        else:
            current["record"].grouped += 1

    session = alert_factory(device, on_ingest) if alert_factory is not None else None
    records, start = [], None
    iterator = iter(frames())
    try:
        while True:
            decode_start = clock()
            try:
                frame = next(iterator)
            except StopIteration:
                break
            decode_ms = (clock() - decode_start) * 1000
            if start is None:
                start = decode_start
            due = start + frame.index / fps
            if clock() < due:
                sleep(due - clock())
            arrival = clock()  # frame_arrival: decoded and due, handed to the processor
            captured = CapturedFrame(frame.image, frame.frame_id, 0, frame.timestamp_s, arrival,
                                     now_iso() if now_iso else datetime.now(timezone.utc).isoformat(), 0)
            packet = pipeline.process(captured)
            issued = clock()  # forecast_issued
            forecasts = packet.get("forecasts", [])
            scored = [r for r in forecasts if r.get("score") is not None]
            stage = dict(packet.get("stage_ms") or {})
            record = FrameRecord(frame.index, frame.frame_id, frame.timestamp_s, late=arrival - due > 1.0 / fps,
                                 busy_ms=0.0, stages={"decode_ms": decode_ms, **stage}, arrival=arrival)
            if scored:
                record.forecast_ms = (issued - arrival) * 1000
                record.scored_forecasts = len(scored)
                record.exceeds_horizon = sum("latency_exceeds_horizon" in r.get("data_quality", []) for r in scored)
                record.forecast_ids = [r["forecast_id"] for r in scored]
                timing = scored[0].get("latency_ms", {})
                record.stages.update(gru_forward_ms=timing.get("forward_ms"), gru_inference_ms=timing.get("inference_ms"))
            if session is not None:
                current.update(record=record, arrival=arrival)
                alert_start = clock()
                # The live horizon check inside feed() uses time.monotonic; only valid with the real clock.
                session.feed(frame.frame_id, frame.timestamp_s, forecasts, image=frame.image,
                             observed_monotonic=arrival if clock is time.monotonic else None)
                record.stages["alert_ms"] = (clock() - alert_start) * 1000
            record.done = clock()
            record.busy_ms = (record.done - arrival) * 1000
            records.append(record)
    finally:
        if session is not None:
            session.close("benchmark_finished")
    return records


def device_result(device, records: list[FrameRecord], *, warmup: int, fps: float) -> dict:
    """Warm-up counts from the first frame that issued a forecast, so detector, pose AND GRU
    (e.g. MPS kernel compilation) are warm; earlier frames only fill the feature history."""
    first = next((r.index for r in records if r.forecast_ms is not None), None)
    history_fill = first if first is not None else 0
    measured = [r for r in records if r.index >= history_fill + warmup]
    excluded = [r for r in records if r.index < history_fill + warmup]
    busy_s = sum(r.busy_ms for r in measured) / 1000
    # Paced wall time of the measured part: first measured arrival to the end of the last frame.
    wall_s = measured[-1].done - measured[0].arrival if measured else 0.0
    scored = sum(r.scored_forecasts for r in measured)
    exceeded = sum(r.exceeds_horizon for r in measured)
    return {
        "device": device, "status": "measured",
        "input_digest": input_digest((r.frame_id, r.timestamp_s) for r in records),
        "frames": {"replayed": len(records), "history_fill": history_fill,
                   "warmup": len(excluded) - history_fill if len(excluded) > history_fill else 0,
                   "measured": len(measured), "late": sum(r.late for r in measured), "dropped": 0},
        "frame_to_forecast_ms": summarize(r.forecast_ms for r in measured if r.forecast_ms is not None),
        "frame_to_alert_ms": summarize(v for r in measured for v in r.alert_ms),
        "alerts": {"created": sum(len(r.alert_ms) for r in measured),
                   "grouped_forecasts": sum(r.grouped for r in measured),
                   "created_during_warmup": sum(len(r.alert_ms) for r in excluded)},
        "stage_median_ms": {s: summarize(r.stages[s] for r in measured if r.stages.get(s) is not None)["median"]
                            for s in STAGES},
        "stage_samples": {s: sum(r.stages.get(s) is not None for r in measured) for s in STAGES},
        "processing_fps": len(measured) / wall_s if wall_s > 0 else None,   # <= source FPS when keeping up
        "capacity_fps": len(measured) / busy_s if busy_s > 0 else None,
        "forecasts": {"scored_records": scored, "latency_exceeds_horizon": exceeded,
                      "latency_exceeds_horizon_share": exceeded / scored if scored else None},
    }


# ---- environment ---------------------------------------------------------------------------
def _command(args) -> str | None:
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=5, check=True).stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def _version(package):
    try:
        return package_metadata.version(package)
    except package_metadata.PackageNotFoundError:
        return None


def hardware_info() -> dict:
    cpu = (_command(["sysctl", "-n", "machdep.cpu.brand_string"]) if sys.platform == "darwin" else None)
    if cpu is None and Path("/proc/cpuinfo").is_file():
        cpu = next((line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
                    if line.startswith("model name")), None)
    ram = None
    try:
        ram = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (ValueError, OSError, AttributeError):
        memsize = _command(["sysctl", "-n", "hw.memsize"])
        ram = int(memsize) if memsize and memsize.isdigit() else None
    info = {"cpu": cpu or platform.processor() or None, "cpu_cores": os.cpu_count(),
            "ram_gb": round(ram / 2**30, 1) if ram else None, "os": platform.platform(),
            "python": platform.python_version(), "torch": _version("torch"),
            "ultralytics": _version("ultralytics"), "opencv": _version("opencv-python") or _version("opencv-python-headless"),
            "numpy": _version("numpy"), "gpu": None, "mps_available": False, "cuda_available": False}
    try:
        import torch

        info["mps_available"] = bool(torch.backends.mps.is_available())
        info["cuda_available"] = bool(torch.cuda.is_available())
        if info["cuda_available"]:
            info["gpu"] = torch.cuda.get_device_name(0)
        elif info["mps_available"]:
            info["gpu"] = f"Apple MPS ({info['cpu']})"
        info["torch_threads"] = torch.get_num_threads()
    except ImportError:
        pass
    return info


def git_commit() -> dict:
    commit = _command(["git", "-C", str(ROOT), "rev-parse", "HEAD"])
    dirty = _command(["git", "-C", str(ROOT), "status", "--porcelain", "--untracked-files=no"])
    return {"commit": commit, "dirty": bool(dirty)}


def device_unavailable(device) -> tuple[str, str] | None:
    """(code, message) when the device cannot run the pipeline, else None."""
    from src.vision.anticipation import torch_device
    from src.vision.anticipation_artifact import ArtifactError

    try:
        torch_device(device)
    except ArtifactError as exc:
        return exc.code, str(exc)
    if _version("ultralytics") is None:
        return "ml_dependencies_missing", "Install requirements-ml.txt (ultralytics) to run the vision pipeline."
    return None


def video_info(path: Path, fps: float, replayed: int) -> dict:
    import cv2

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    cap = cv2.VideoCapture(str(path))
    try:
        width, height = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        native_fps, total = float(cap.get(cv2.CAP_PROP_FPS)), int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    finally:
        cap.release()
    return {"name": path.name, "sha256": digest.hexdigest(), "width": width, "height": height,
            "native_fps": native_fps if math.isfinite(native_fps) else None, "native_frames": total,
            "replay_fps": fps, "replayed_frames": replayed}


# ---- artifact ------------------------------------------------------------------------------
def build_diagnostic_artifact(root: Path, settings: dict) -> str:
    """Zero-weight GRU with the default architecture and a pickup-biased head: forecasts on every
    ready window so alerts occur. Same compute as a real model; no quality claim. Needs PyTorch."""
    import torch

    from src.vision.export_gru import export_artifact
    from src.vision.gru_model import ActionGRU
    from src.vision.interaction_features import FEATURE_NAMES, SCHEMA_VERSION
    from src.vision.pose_features import feature_options

    config, pose_model, pose_confidence = feature_options(settings["features"])
    horizons = sorted(settings["anticipation"]["horizons_s"])
    model = ActionGRU(horizons=len(horizons))
    with torch.no_grad():
        for parameter in model.parameters():
            parameter.zero_()
        model.head.bias.copy_(torch.tensor([-2.0, 3.0, -1.0] * len(horizons)))
    metadata = {"format_version": "motionscope-gru-v1", "purpose": "test_fixture",
                "model_version": "diagnostic-latency-v1", "schema_version": SCHEMA_VERSION,
                "feature_names": list(FEATURE_NAMES), "feature_config": config.to_dict(),
                "pose_model": pose_model, "pose_confidence": pose_confidence,
                "detector_model": settings.get("model", "yolo11n.pt"), "tracker": settings["tracker"],
                "detection_confidence": settings["confidence"], "labels": ["none", "pickup", "handover"],
                "horizons_s": horizons, "architecture": {"hidden_size": 128, "num_layers": 2},
                "normalization": {"fit_split": "train", "mean": [0.0] * len(FEATURE_NAMES),
                                  "std": [1.0] * len(FEATURE_NAMES)},
                "temperature": [1.0] * len(horizons),
                "thresholds": {"pickup": [0.5] * len(horizons), "handover": [0.5] * len(horizons)},
                "training": {"data_version": "diagnostic-latency-only", "split_version": "diagnostic-latency-only",
                             "run_id": "dip-79-diagnostic-not-trained"},
                "handover_target": "receiver_first_contact_during_confirmed_transfer"}
    export_artifact(model.state_dict(), metadata, Path(root) / "diagnostic-latency")
    return "diagnostic-latency"


# ---- run -----------------------------------------------------------------------------------
def analysis_settings(model_id, horizons, classes) -> dict:
    from src.backend.schemas import AnalysisSettings

    settings = AnalysisSettings.model_validate({
        "classes": classes, "features": {"enabled": True},
        "anticipation": {"enabled": True, "model_id": model_id, "horizons_s": horizons},
        "alerts": {"enabled": True, "save_clips": True}}).model_dump()
    return {**settings, "model": "yolo11n.pt"}


def benchmark(video: Path, devices, *, fps, frames, warmup, models_root, model_id=None, diagnostic=False,
              allow_test_fixture=False, horizons=(1.0,), classes=("person", "laptop", "backpack", "suitcase"),
              out=Path("out/latency"), latency_records=False, pipeline_factory=None, frame_source=None,
              clock=time.monotonic, sleep=time.sleep, device_check=None) -> tuple[Path, dict]:
    """Run every device on the same replayed input; write results.json and report.md."""
    from src.backend.alert_models import AlertSettings
    from src.backend.alerts import AlertStore
    from src.vision.alert_evidence import AlertSession
    from src.vision.anticipation_artifact import read_artifact

    work = Path(tempfile.mkdtemp(prefix="dip79-"))
    try:
        if diagnostic:
            models_root = work / "models"
            model_id = None
        settings = analysis_settings(model_id or "diagnostic-latency", list(horizons), list(classes))
        if diagnostic:
            model_id = build_diagnostic_artifact(models_root, settings)
        fixture = diagnostic or allow_test_fixture
        _, manifest = read_artifact(models_root, model_id, allow_test_fixture=fixture)
        diagnostic_run = manifest.purpose != "trained"
        source = frame_source or (lambda: replay_frames(video, fps, frames))

        def default_pipeline(device):
            from src.vision.live_capture import CameraPipeline

            device_settings = {**settings, "anticipation": {**settings["anticipation"], "device": device}}
            return CameraPipeline(f"latency-{device}", {"settings": device_settings, "device": device,
                                                        "_anticipation_model_root": str(models_root),
                                                        "_allow_test_fixture": fixture})

        def alert_factory(device, on_ingest):
            # No Telegram notifier: delivery is asynchronous and never part of alert latency.
            return AlertSession(AlertStore(work / f"alerts-{device.replace(':', '')}"), AlertSettings(**settings["alerts"]),
                                "camera", f"latency-{device}", f"latency-{device}", notifier=None,
                                on_ingest=on_ingest, _allow_test_fixture=diagnostic_run)

        results, all_records = [], {}
        for device in devices:
            reason = (device_check or device_unavailable)(device)
            if reason is not None:
                results.append({"device": device, "status": "skipped", "reason": reason[0], "message": reason[1]})
                continue
            started = clock()
            records = run_device(device, source, pipeline_factory or default_pipeline, alert_factory,
                                 fps=fps, clock=clock, sleep=sleep)
            results.append(device_result(device, records, warmup=warmup, fps=fps))
            results[-1]["run_wall_s"] = clock() - started
            all_records[device] = records
        digests = {r["input_digest"] for r in results if r["status"] == "measured"}
        replayed = max((r["frames"]["replayed"] for r in results if r["status"] == "measured"), default=0)
        run = {
            "format_version": "dip-79-latency-v1",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "diagnostic": diagnostic_run, "note": DIAGNOSTIC_NOTE if diagnostic_run else None,
            "git": git_commit(), "hardware": hardware_info(),
            "model": {"model_id": model_id, "model_version": manifest.model_version,
                      "weights_sha256": manifest.weights_sha256, "artifact_purpose": manifest.purpose,
                      "architecture": manifest.architecture.model_dump()},
            "input": (video_info(video, fps, replayed) if frame_source is None
                      else {"name": Path(video).name, "replay_fps": fps, "replayed_frames": replayed}),
            "matched_input": len(digests) <= 1,
            "settings": {"analysis": settings, "fps": fps, "frames": frames, "warmup": warmup,
                         "devices": list(devices), "clock": "time.monotonic (one clock per run)",
                         "statistics": "median; nearest-rank p95 (as DIP-56); history-fill frames before the "
                                       "first forecast and the next `warmup` frames are excluded",
                         "timestamps": {"frame_arrival": "frame decoded and due at its 1/fps slot",
                                        "forecast_issued": "CameraPipeline.process returned the forecast",
                                        "alert_created": "AlertStore.ingest returned created=True"}},
            "results": results,
        }
        run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + hashlib.sha256(
            json.dumps([run["input"], run["model"], run["settings"]], sort_keys=True, default=str).encode()).hexdigest()[:8]
        run["run_id"] = run_id
        target = Path(out) / run_id
        target.mkdir(parents=True, exist_ok=True)
        (target / "results.json").write_text(json.dumps(run, indent=2, allow_nan=False) + "\n")
        (target / "report.md").write_text(report_markdown(run))
        if latency_records:
            for device, records in all_records.items():
                lines = [json.dumps({"request_id": fid, "system_latency_ms": r.forecast_ms})
                         for r in records if r.index >= warmup and r.forecast_ms is not None for fid in r.forecast_ids]
                (target / f"latency-{device.replace(':', '')}.jsonl").write_text("".join(l + "\n" for l in lines))
        return target, run
    finally:
        shutil.rmtree(work, ignore_errors=True)  # temporary alert DB/clips and diagnostic weights


def _fmt(value, digits=1):
    return "–" if value is None else f"{value:.{digits}f}"


def report_markdown(run: dict) -> str:
    lines = [f"# DIP-79 latency benchmark `{run['run_id']}`", ""]
    if run["diagnostic"]:
        lines += [f"> **{DIAGNOSTIC_NOTE}** (artifact purpose `{run['model']['artifact_purpose']}`).", ""]
    hw, model, video = run["hardware"], run["model"], run["input"]
    lines += [f"- Hardware: {hw.get('cpu')}, {hw.get('cpu_cores')} cores, {hw.get('ram_gb')} GB RAM, GPU: {hw.get('gpu')}",
              f"- Software: {hw.get('os')}, Python {hw.get('python')}, torch {hw.get('torch')}, "
              f"ultralytics {hw.get('ultralytics')}, OpenCV {hw.get('opencv')}",
              f"- Model: `{model['model_id']}` {model['model_version']} (sha256 {str(model['weights_sha256'])[:12]}…, "
              f"{model['artifact_purpose']})",
              f"- Input: `{video['name']}` replayed at {video['replay_fps']} FPS, {video['replayed_frames']} frames, "
              f"warm-up {run['settings']['warmup']} frames after the first forecast; matched input: {run['matched_input']}",
              f"- Commit: {run['git']['commit']}{' (dirty)' if run['git']['dirty'] else ''}", "",
              "| Device | n fc | Frame→forecast median / p95 / max (ms) | n alert | Frame→alert median / p95 (ms) "
              "| Proc. FPS | Capacity FPS | Late | > horizon |",
              "|---|---|---|---|---|---|---|---|---|"]
    for r in run["results"]:
        if r["status"] != "measured":
            lines.append(f"| {r['device']} | skipped: `{r['reason']}` | | | | | | | |")
            continue
        f, a = r["frame_to_forecast_ms"], r["frame_to_alert_ms"]
        share = r["forecasts"]["latency_exceeds_horizon_share"]
        lines.append(f"| {r['device']} | {f['count']} | {_fmt(f['median'])} / {_fmt(f['p95'])} / {_fmt(f['max'])} "
                     f"| {a['count']} | {_fmt(a['median'])} / {_fmt(a['p95'])} | {_fmt(r['processing_fps'])} "
                     f"| {_fmt(r['capacity_fps'])} | {r['frames']['late']}/{r['frames']['measured']} "
                     f"| {'–' if share is None else f'{share:.1%}'} |")
    lines += ["", "Stage medians (ms):", "", "| Device | " + " | ".join(STAGES) + " |",
              "|---|" + "---|" * len(STAGES)]
    for r in run["results"]:
        if r["status"] == "measured":
            lines.append(f"| {r['device']} | " + " | ".join(_fmt(r["stage_median_ms"][s], 2) for s in STAGES) + " |")
    lines += ["", "Not measured: sensor exposure, camera transport, network to the browser, screen display.", ""]
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--video", required=True, type=Path)
    parser.add_argument("--devices", default="cpu,mps", help="comma-separated: cpu, mps, cuda:0")
    parser.add_argument("--fps", type=float, default=10.0)
    parser.add_argument("--frames", type=int, default=600)
    parser.add_argument("--warmup", type=int, default=30)
    parser.add_argument("--models-root", type=Path, default=Path(os.environ.get("MOVDET_ANTICIPATION_MODELS", "models/anticipation")))
    parser.add_argument("--model-id", help="installed artifact (DIP-69); default: the active model")
    parser.add_argument("--diagnostic-model", action="store_true",
                        help="generate a zero-weight GRU that forecasts on every window so alerts occur; " + DIAGNOSTIC_NOTE)
    parser.add_argument("--allow-test-fixture", action="store_true", help="accept an installed test-fixture artifact (diagnostic)")
    parser.add_argument("--horizons", default="1.0", help="comma-separated subset of 0.5,1,2")
    parser.add_argument("--latency-records", action="store_true", help="also write DIP-47 latency-measurement JSONL")
    parser.add_argument("--out", type=Path, default=Path("out/latency"))
    args = parser.parse_args(argv)
    devices = [d.strip() for d in args.devices.split(",") if d.strip()]
    if not devices or len(set(devices)) != len(devices) or not set(devices) <= set(DEVICES):
        parser.error(f"--devices must be a unique subset of {', '.join(DEVICES)}")
    if not 1 <= args.fps <= 30 or not 1 <= args.frames <= 100000 or not 0 <= args.warmup < args.frames:
        parser.error("need 1 <= fps <= 30, 1 <= frames <= 100000 and 0 <= warmup < frames")
    if not args.video.is_file():
        parser.error("--video must be an existing file")
    model_id = args.model_id
    if not args.diagnostic_model and model_id is None:
        from src.backend.model_registry import resolve_model_id

        model_id = resolve_model_id(args.models_root)
    target, run = benchmark(args.video, devices, fps=args.fps, frames=args.frames, warmup=args.warmup,
                            models_root=args.models_root, model_id=model_id, diagnostic=args.diagnostic_model,
                            allow_test_fixture=args.allow_test_fixture,
                            horizons=tuple(float(h) for h in args.horizons.split(",")),
                            out=args.out, latency_records=args.latency_records)
    print((target / "report.md").read_text())
    print(f"results: {target / 'results.json'}")


if __name__ == "__main__":
    main()
