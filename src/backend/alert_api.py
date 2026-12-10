"""Alert history, manual review and evidence contract (DIP-60)."""
from __future__ import annotations

import csv
import io
import json
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, Response

from .alert_models import Action, AlertPage, AlertResource, ConfirmationUpdate, ReviewState, aware_time
from .alerts import ReviewConflict


def alert_filters(source_kind: Literal["file", "camera"] | None = None,
                  run_id: str | None = Query(None, max_length=128),
                  source_id: str | None = Query(None, max_length=1024),
                  action: Action | None = None,
                  object_class: Literal["laptop", "backpack", "suitcase"] | None = None,
                  model_version: str | None = Query(None, max_length=96),
                  min_score: float | None = Query(None, ge=0, le=1, allow_inf_nan=False),
                  confirmation: ReviewState | None = None,
                  clip_state: Literal["pending", "encoding", "ready", "partial", "disabled", "failed", "interrupted", "missing"] | None = None,
                  since: datetime | None = None, until: datetime | None = None):
    try:
        if since is not None:
            aware_time(since)
        if until is not None:
            aware_time(until)
        if since is not None and until is not None and since > until:
            raise ValueError("since must be before until")
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    return {"source_kind": source_kind, "run_id": run_id, "source_id": source_id, "action": action,
            "object_class": object_class, "model_version": model_version, "min_score": min_score,
            "confirmation": confirmation, "clip_state": clip_state,
            "since": since.isoformat() if since else None, "until": until.isoformat() if until else None}


def alert_router(store):
    router = APIRouter(prefix="/api/alerts", tags=["alerts"])

    def find(alert_id):
        result = store.get(alert_id)
        if result is None:
            raise HTTPException(404, "Alert not found.")
        return result

    def read_page(filters, limit, cursor):
        try:
            return store.page(filters, limit=limit, cursor=cursor)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    @router.get("", response_model=AlertPage)
    def history(filters: dict = Depends(alert_filters), limit: int = Query(50, ge=1, le=100),
                cursor: str | None = Query(None, max_length=512)):
        """Insert-stable keyset pagination. Filters use the immutable first forecast."""
        return read_page(filters, limit, cursor)

    @router.get("/export.json", response_model=AlertPage)
    def export_json(filters: dict = Depends(alert_filters), limit: int = Query(100, ge=1, le=100),
                    cursor: str | None = Query(None, max_length=512)):
        """Export one bounded page; follow next_cursor with the same filters."""
        return read_page(filters, limit, cursor)

    @router.get("/export.csv", response_class=Response)
    def export_csv(filters: dict = Depends(alert_filters), limit: int = Query(100, ge=1, le=100),
                   cursor: str | None = Query(None, max_length=512)):
        page = read_page(filters, limit, cursor)
        sink = io.StringIO(newline="")
        fields = ["schema_version", "id", "source_kind", "run_id", "source_id", "issued_at", "observation_time_s",
                  "frame_id", "object_id", "person_ids", "object_class", "action", "horizon_s", "score", "threshold",
                  "model_version", "weights_sha256", "policy_version", "forecast_count", "peak_score",
                  "last_observation_time_s", "confirmation", "reviewer", "note", "clip_state", "clip_url", "forecast_json"]
        writer = csv.DictWriter(sink, fieldnames=fields)
        writer.writeheader()
        for alert in page["alerts"]:
            f, review, clip = alert["forecast"], alert["confirmation"], alert["clip"]
            row = {k: f[k] for k in ("issued_at", "observation_time_s", "frame_id", "object_id", "object_class",
                                    "action", "horizon_s", "score", "threshold", "model_version", "weights_sha256")}
            row.update({k: alert[k] for k in ("id", "source_kind", "run_id", "source_id", "policy_version", "forecast_count", "peak_score")})
            row.update(schema_version="alerts-v1", person_ids=json.dumps(f["person_ids"]),
                       last_observation_time_s=alert["last_forecast"]["observation_time_s"],
                       confirmation=review["status"], reviewer=review["reviewer"], note=review["note"],
                       clip_state=clip["state"], clip_url=clip["url"], forecast_json=json.dumps(f, allow_nan=False))
            # CSV quoting alone does not prevent spreadsheet formula evaluation.
            writer.writerow({k: "'" + v if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@")) else v
                             for k, v in row.items()})
        return Response(sink.getvalue(), media_type="text/csv", headers={
            "Content-Disposition": 'attachment; filename="motionscope-alerts.csv"',
            "X-MotionScope-Schema": "alerts-v1", "X-Next-Cursor": page["next_cursor"] or ""})

    @router.get("/{alert_id}", response_model=AlertResource)
    def detail(alert_id: str):
        return find(alert_id)

    @router.patch("/{alert_id}/confirmation", response_model=AlertResource,
                  responses={409: {"description": "Review revision changed; refresh before retrying"}})
    def confirm(alert_id: str, update: ConfirmationUpdate):
        find(alert_id)
        try:
            return store.confirm(alert_id, update)
        except ReviewConflict:
            raise HTTPException(409, {"code": "confirmation_revision_conflict"}) from None

    @router.get("/{alert_id}/clip", response_class=FileResponse,
                responses={202: {"description": "Pre/post-roll collection or encoding in progress"},
                           409: {"description": "Recording disabled, failed or interrupted"},
                           404: {"description": "Alert or evidence file missing"}})
    def clip(alert_id: str):
        result = find(alert_id)
        state = result["clip"]["state"]
        if state in {"pending", "encoding"}:
            raise HTTPException(202, {"code": "clip_pending", "state": state}, headers={"Retry-After": "1"})
        if state not in {"ready", "partial"}:
            raise HTTPException(404 if state == "missing" else 409,
                                {"code": "clip_" + state, "state": state})
        path = store.clip_path(alert_id)
        if not path.is_file():
            store.update_clip(alert_id, state="missing", url=None, error_code="clip_file_missing")
            raise HTTPException(404, {"code": "clip_missing"})
        return FileResponse(path, media_type="video/mp4", filename=f"motionscope-alert-{alert_id}.mp4",
                            headers={"X-Clip-Completeness": state})

    return router
