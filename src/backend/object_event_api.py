"""DIP-68: search object events of a job by item and video time; per-job annotation store."""
from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Query, Request

from .alerts import AlertStorageError
from .object_events import (ANNOTATIONS_FILE, KINDS, MAX_ANNOTATION_BYTES, SOURCES, TOUCH_MAX_DISTANCE,
                            TOUCH_MAX_GAP_SAMPLES, TOUCH_MIN_SAMPLES, AnnotationError, EventQuery,
                            ObjectEventResponse, ObjectClass, alert_events, annotation_events, counts,
                            detect_touches, read_feature_frames, save_annotations, select,
                            validate_label_file)
from .schemas import JobStatus

STATUS = {404: {"description": "Job not found"}, 409: {"description": "Job is not finished"}}


def _subset(raw: str, allowed: tuple[str, ...], name: str) -> list[str]:
    values = [v.strip() for v in raw.split(",") if v.strip()]
    if not values or len(set(values)) != len(values) or not set(values) <= set(allowed):
        raise HTTPException(422, f"{name} must be a comma-separated subset of {', '.join(allowed)}.")
    return [v for v in allowed if v in values]


def object_event_router(manager, alerts) -> APIRouter:
    router = APIRouter()

    def finished_job(job_id: str):
        job = manager.get(job_id)
        if job is None:
            raise HTTPException(404, "Job not found.")
        if job.status != JobStatus.done:
            raise HTTPException(409, f"Results are not ready: job is {job.status.value}.")
        return job

    def result(job_id: str) -> dict:
        try:
            return json.loads((manager.output_dir(job_id) / "tracks.json").read_text())
        except (OSError, ValueError):
            raise HTTPException(409, "Job results are unavailable.") from None

    # ---- annotations ---------------------------------------------------------------------
    @router.put("/api/jobs/{job_id}/annotations", tags=["annotations"],
                responses={**STATUS, 413: {"description": "Label file larger than 2 MiB"},
                           422: {"description": "Invalid label file or track IDs not in this job"}})
    async def put_annotations(job_id: str, request: Request) -> dict:
        """Store the exported DIP-50 label file for this job (replaces the previous one atomically)."""
        finished_job(job_id)
        raw = await request.body()
        if len(raw) > MAX_ANNOTATION_BYTES:
            raise HTTPException(413, "Label file must be at most 2 MiB.")
        try:
            data = json.loads(raw)
        except ValueError:
            raise HTTPException(422, {"code": "invalid_label_file", "errors": ["body is not valid JSON"]}) from None
        track_ids = {t.get("id") for t in result(job_id).get("tracks", []) if isinstance(t, dict)}
        try:
            data = validate_label_file(data, track_ids)
        except AnnotationError as exc:
            raise HTTPException(422, {"code": "invalid_label_file", "errors": exc.errors}) from None
        save_annotations(manager.job_dir(job_id), data)
        return {"job_id": job_id, "annotations": len(data["annotations"]),
                "reviewed": data.get("reviewed", True) is not False}

    @router.get("/api/jobs/{job_id}/annotations", tags=["annotations"], responses=STATUS)
    def get_annotations(job_id: str) -> dict:
        """The stored label file, or 404 with code annotations_not_found."""
        finished_job(job_id)
        path = manager.job_dir(job_id) / ANNOTATIONS_FILE
        if not path.is_file():
            raise HTTPException(404, {"code": "annotations_not_found"})
        return json.loads(path.read_text())

    # ---- search --------------------------------------------------------------------------
    @router.get("/api/jobs/{job_id}/object-events", response_model=ObjectEventResponse, tags=["search"],
                responses={**STATUS, 422: {"description": "Invalid query"}})
    def object_events(
        job_id: str,
        object_class: ObjectClass | None = None,
        object_id: int | None = Query(None, ge=0),
        start_s: float | None = Query(None, ge=0, allow_inf_nan=False),
        end_s: float | None = Query(None, ge=0, allow_inf_nan=False),
        kinds: str = Query(",".join(KINDS), description="Comma-separated subset of touch,pickup,handover"),
        sources: str = Query(",".join(SOURCES), description="Comma-separated subset of annotation,alert,contact"),
        include_unreviewed: bool = Query(False, description="Also return annotations that are not confirmed"),
        touch_max_distance: float = Query(TOUCH_MAX_DISTANCE, ge=0, le=0.5, allow_inf_nan=False),
        touch_min_samples: int = Query(TOUCH_MIN_SAMPLES, ge=1, le=100),
        touch_max_gap_samples: int = Query(TOUCH_MAX_GAP_SAMPLES, ge=0, le=50),
    ) -> ObjectEventResponse:
        """Touches, pickups and handovers of one object/class in [start_s, end_s] (inclusive).

        The interval applies to ``time_s``: contact_s for annotations, start_s for touches and the
        forecast time for alerts. Forecasts are never presented as observed events.
        """
        if object_class is None and object_id is None:
            raise HTTPException(422, "Give object_class, object_id or both.")
        if start_s is not None and end_s is not None and start_s > end_s:
            raise HTTPException(422, "start_s must be <= end_s.")
        query = EventQuery(object_class=object_class, object_id=object_id, start_s=start_s, end_s=end_s,
                           kinds=_subset(kinds, KINDS, "kinds"), sources=_subset(sources, SOURCES, "sources"),
                           include_unreviewed=include_unreviewed, touch_max_distance=touch_max_distance,
                           touch_min_samples=touch_min_samples, touch_max_gap_samples=touch_max_gap_samples)
        job = finished_job(job_id)
        output = result(job_id)
        events, notes = [], []
        available = {"annotation": False, "alert": False, "contact": False}

        path = manager.job_dir(job_id) / ANNOTATIONS_FILE
        if path.is_file():
            available["annotation"] = True
            if "annotation" in query.sources:
                events += annotation_events(job_id, json.loads(path.read_text()))
        else:
            notes.append("No annotations stored for this job (PUT /api/jobs/{job_id}/annotations).")

        if job.settings.alerts.enabled:
            available["alert"] = True
            if "alert" in query.sources:
                try:
                    page, cursor = [], None
                    for _ in range(100):  # bounded: at most 10 000 alerts per job
                        batch = alerts.page({"source_kind": "file", "run_id": job_id}, limit=100, cursor=cursor)
                        page += batch["alerts"]
                        cursor = batch["next_cursor"]
                        if cursor is None:
                            break
                    events += alert_events(job_id, page)
                except AlertStorageError:
                    available["alert"] = False
                    notes.append("Alert history is unavailable; alert events are missing.")
        else:
            notes.append("Alerts were not enabled for this job.")

        features = manager.output_dir(job_id) / "features.jsonl"  # fixed name written by the pipeline
        if output.get("features") and features.is_file():
            available["contact"] = True
            if "contact" in query.sources and "touch" in query.kinds:
                try:
                    events += detect_touches(job_id, read_feature_frames(features), max_distance=touch_max_distance,
                                             min_samples=touch_min_samples, max_gap=touch_max_gap_samples)
                except (OSError, ValueError, KeyError, TypeError, IndexError):
                    available["contact"] = False
                    notes.append("Feature records are unreadable or incompatible; no contact events.")
        else:
            notes.append("Features were not extracted for this job; no contact (touch) events.")

        chosen = select(events, query)
        return ObjectEventResponse(job_id=job_id, query=query, events=chosen, counts=counts(chosen),
                                   sources_available=available, notes=notes)

    return router
