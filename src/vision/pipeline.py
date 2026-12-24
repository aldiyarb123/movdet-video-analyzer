"""Full analysis pipeline: detect + track -> motion filter -> extractor -> report.

Called by the API worker (`MOVDET_PROCESSOR=pipeline`, src/backend/jobs.py) and usable
from the command line:
    python -m src.vision.pipeline video.mp4 --out out/job1 [--backend mog2]

`settings` uses the API format (src/backend/schemas.py):
    {"classes": [...], "confidence": 0.35, "tracker": "bytetrack", "backend": "yolo",
     "motion": {"min_displacement_px": 25, "window_frames": 15},
     "extraction": {"max_crops_per_track": 5, "clip_padding_seconds": 1.0,
                    "save_crops": true, "save_clips": true}}   # extraction is optional
"""
from __future__ import annotations

import argparse
import inspect
import json
from contextlib import ExitStack
from pathlib import Path
from typing import Any, Callable

from src.reporting.export import TrackReport, export_csv_report, export_json_report
from src.vision.extractor import extract
from src.vision.frame_processing import FrameObservation, check_cancelled
from src.vision.motion_filter import classify_tracks
from src.vision.interaction_features import FeatureFrame, SCHEMA_VERSION

DETECT_SHARE = 0.8  # share of the progress bar used by detection + tracking


def _scaled(progress: Callable[[float], None] | None, lo: float, hi: float):
    if progress is None:
        return None
    return lambda p: progress(lo + (hi - lo) * p)


def detect_and_track(video: Path, settings: dict, progress=None, should_stop=None,
                     on_observation=None, on_features=None, on_forecasts=None, model_root=None,
                     source_id=None, on_processed_frame=None) -> dict[str, Any]:
    backend = settings.get("backend", "yolo")
    if backend == "mog2":
        if on_observation is not None or on_features is not None or settings.get("anticipation", {}).get("enabled"):
            raise ValueError("Causal object observations require backend=yolo; MOG2 is the motion baseline.")
        from src.vision.baseline_mog2 import run

        kwargs = {"progress": progress, "should_stop": should_stop}
        accepted = inspect.signature(run).parameters
        result = run(video, **{k: v for k, v in kwargs.items() if k in accepted and v is not None})
        for t in result["tracks"]:
            t.setdefault("class", "object")
        return result
    if backend == "yolo":
        from src.vision.detector_tracker import track_video

        return track_video(
            video, model=settings.get("model", "yolo11n.pt"), tracker=settings.get("tracker", "bytetrack"),
            confidence=settings.get("confidence", 0.35), classes=settings.get("classes"),
            progress=progress, should_stop=should_stop, on_observation=on_observation,
            device=settings.get("device"),
            on_features=on_features, feature_settings=settings.get("features"),
            anticipation_settings=settings.get("anticipation"), on_forecasts=on_forecasts, model_root=model_root,
            source_id=source_id,
            **({"single_object_class": settings["single_object_class"]} if settings.get("single_object_class") else {}),
            **({"on_processed_frame": on_processed_frame} if on_processed_frame is not None else {}),
        )
    raise ValueError(f"Unknown backend: {backend}")


def run_pipeline(
    video: str | Path,
    out_dir: str | Path,
    settings: dict | None = None,
    progress: Callable[[float], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
    job_id: str | None = None,
    *,
    on_observation: Callable[[FrameObservation], None] | None = None,
    on_features: Callable[[FeatureFrame], None] | None = None,
    on_forecasts: Callable[[dict], None] | None = None,
    model_root=None,
    alerts_root=None,
) -> dict[str, Any]:
    video, out_dir = Path(video), Path(out_dir)
    settings = settings or {}
    motion = settings.get("motion", {})
    extraction = settings.get("extraction", {})
    out_dir.mkdir(parents=True, exist_ok=True)
    job_id = job_id or out_dir.parent.name or "job"

    check_cancelled(should_stop)
    feature_settings = settings.get("features", {})
    anticipation_settings = settings.get("anticipation", {})
    with ExitStack() as stack:
        from src.vision.alert_evidence import AlertSession

        evidence = AlertSession.from_settings(alerts_root, settings, "file", job_id, job_id)
        frame_callback = None
        if evidence is not None:
            stack.enter_context(evidence)
            def frame_callback(image, observation, forecasts):
                evidence.feed(observation.frame_id, observation.timestamp_s, forecasts, image=image)
        feature_callback = on_features
        if feature_settings.get("enabled", False):
            from src.vision.pose_features import FeatureJSONLWriter

            writer = stack.enter_context(FeatureJSONLWriter(out_dir / "features.jsonl", feature_settings,
                                                          settings.get("device")))

            def feature_callback(frame):
                writer.write(frame)
                if on_features is not None:
                    on_features(frame)

        forecast_callback = on_forecasts
        if anticipation_settings.get("enabled"):
            from src.vision.anticipation import ForecastJSONLWriter

            forecast_writer = stack.enter_context(ForecastJSONLWriter(out_dir / "forecasts.jsonl", anticipation_settings))

            def forecast_callback(record):
                forecast_writer.write(record)
                if on_forecasts is not None:
                    on_forecasts(record)

        result = detect_and_track(video, settings, _scaled(progress, 0.0, DETECT_SHARE), should_stop,
                                  on_observation=on_observation, on_features=feature_callback,
                                  on_forecasts=forecast_callback, model_root=model_root, source_id=job_id,
                                  **({"on_processed_frame": frame_callback} if frame_callback is not None else {}))
    check_cancelled(should_stop)
    tracks = classify_tracks(result["tracks"], motion.get("min_displacement_px", 25.0), motion.get("window_frames", 15))
    tracks = extract(
        video, tracks, out_dir,
        max_crops_per_track=extraction.get("max_crops_per_track", 5),
        clip_padding_seconds=extraction.get("clip_padding_seconds", 1.0),
        save_crops=extraction.get("save_crops", True),
        save_clips=extraction.get("save_clips", True),
        progress=_scaled(progress, DETECT_SHARE, 1.0), should_stop=should_stop,
    )
    check_cancelled(should_stop)
    result = {**result, "tracks": tracks, "settings": settings}
    if feature_settings.get("enabled", False):
        result["features"] = {"schema_version": SCHEMA_VERSION, "path": "features.jsonl"}
    if anticipation_settings.get("enabled"):
        result["anticipation"] = {**result.get("anticipation", {}), "path": "forecasts.jsonl", "format_version": "forecast-v1",
                                  "model_id": anticipation_settings.get("model_id")}
    if settings.get("alerts", {}).get("enabled"):
        result["alerts"] = {"schema_version": "alerts-v1", "run_id": job_id}

    job_id = job_id or out_dir.parent.name or "job"
    fps = result.get("fps") or 1.0
    reports = [TrackReport(track_id=str(t["id"]), class_name=t.get("class", "object"),
                           first_time_s=round(t["first_frame"] / fps, 3), last_time_s=round(t["last_frame"] / fps, 3),
                           moving=bool(t["moving"])) for t in tracks]
    export_json_report(out_dir / "report.json", job_id, reports)
    export_csv_report(out_dir / "report.csv", job_id, reports)
    return result


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Run the full MotionScope pipeline on one video")
    ap.add_argument("video")
    ap.add_argument("--out", default="out/pipeline")
    ap.add_argument("--backend", choices=["yolo", "mog2"], default="yolo")
    ap.add_argument("--classes", nargs="*", default=None)
    ap.add_argument("--tracker", choices=["bytetrack", "botsort"], default="bytetrack")
    ap.add_argument("--min-displacement", type=float, default=25.0)
    ap.add_argument("--window-frames", type=int, default=15)
    ap.add_argument("--anticipation-model", help="installed model ID; enables pose/features and GRU forecasts")
    ap.add_argument("--anticipation-device", choices=["cpu", "mps", "cuda:0"], default="cpu")
    ap.add_argument("--horizons", nargs="+", type=float, default=[1.0])
    ap.add_argument("--models-root", help="private artifact root (CLI/server only)")
    ap.add_argument("--save-alerts", action="store_true", help="opt in to persistent alerts and evidence recording")
    ap.add_argument("--alerts-root", default="data/alerts", help="private alert DB/clip directory")
    args = ap.parse_args(argv)
    if args.save_alerts and not args.anticipation_model:
        ap.error("--save-alerts requires --anticipation-model")
    settings = {"backend": args.backend, "classes": args.classes, "tracker": args.tracker,
                "motion": {"min_displacement_px": args.min_displacement, "window_frames": args.window_frames}}
    if args.anticipation_model:
        settings["features"] = {"enabled": True}
        settings["anticipation"] = {"enabled": True, "model_id": args.anticipation_model,
                                    "device": args.anticipation_device, "horizons_s": args.horizons}
    settings["alerts"] = {"enabled": args.save_alerts}
    result = run_pipeline(args.video, args.out, settings, job_id=Path(args.out).name,
                          model_root=args.models_root, alerts_root=args.alerts_root)
    (Path(args.out) / "tracks.json").write_text(json.dumps(result, indent=2))
    moving = [t for t in result["tracks"] if t["moving"]]
    print(f"{result['frames']} frames, {len(result['tracks'])} tracks, {len(moving)} moving, "
          f"{sum(len(t['crops']) for t in moving)} crops, {sum(1 for t in moving if t['clip'])} clips -> {args.out}")


if __name__ == "__main__":
    main()
