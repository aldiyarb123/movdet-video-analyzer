"""Run with: python -m uvicorn src.orchestration.app:app --host 127.0.0.1 --port 8770."""
from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from src.orchestration.service import LabConflict, LabService, LabStorageError
from src.orchestration.worker import ROOT


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profile: Literal["diagnostic", "real"]
    requested_by: str = Field(default="local_operator", min_length=1, max_length=80)
    workflow_id: str | None = Field(default=None, min_length=1, max_length=64)
    workflow_execution_id: str | None = Field(default=None, min_length=1, max_length=64)

    @field_validator("requested_by", "workflow_id", "workflow_execution_id")
    @classmethod
    def clean_context(cls, value):
        if value is not None:
            value = value.strip()
            if not value or any(ord(char) < 32 or ord(char) == 127 for char in value):
                raise ValueError("Audit labels must be nonempty text without control characters.")
        return value


def create_app(*, runs_dir: Path | None = None, data_config: str | None = None, timeout_s: int | None = None):
    @asynccontextmanager
    async def lifespan(application):
        application.state.lab = LabService(
            runs_dir or Path(os.environ.get("MOVDET_LAB_RUNS_DIR", str(ROOT / "out" / "lab-runs"))),
            data_config=data_config if data_config is not None else os.environ.get("MOVDET_LAB_DATA_CONFIG"),
            timeout_s=timeout_s or int(os.environ.get("MOVDET_LAB_STAGE_TIMEOUT_S", "3600")))
        yield
        application.state.lab.close()

    application = FastAPI(title="MotionScope local training lab", version="1.0", lifespan=lifespan)

    @application.middleware("http")
    async def loopback_only(request: Request, call_next):
        host = request.client.host if request.client else ""
        if host not in {"127.0.0.1", "::1", "localhost", "testclient"}:
            return JSONResponse(status_code=403, content={"detail": "The training lab accepts loopback clients only."})
        return await call_next(request)

    @application.exception_handler(KeyError)
    async def missing_handler(request, exc):
        return JSONResponse(status_code=404, content={"detail": "Unknown run or stage."})

    @application.exception_handler(LabConflict)
    async def conflict_handler(request, exc):
        return JSONResponse(status_code=409, content=exc.stage)

    @application.exception_handler(LabStorageError)
    async def storage_handler(request, exc):
        return JSONResponse(status_code=503, content={"run_id": exc.run_id, "stage": exc.stage,
                            "status": "blocked", "reason": exc.reason})

    @application.get("/api/lab/status")
    def status(request: Request):
        return request.app.state.lab.status()

    @application.get("/api/lab/runs")
    def runs(request: Request):
        return {"runs": request.app.state.lab.list_runs()}

    @application.post("/api/lab/runs", status_code=201)
    def create(body: RunRequest, request: Request):
        return request.app.state.lab.create(body.profile, body.model_dump(exclude={"profile"}, exclude_none=True))

    @application.get("/api/lab/runs/{run_id}")
    def run(run_id: str, request: Request):
        return request.app.state.lab.run(run_id)

    @application.get("/api/lab/runs/{run_id}/journal")
    def journal(run_id: str, request: Request):
        return request.app.state.lab.journal(run_id)

    @application.get("/api/lab/runs/{run_id}/stages/{stage}")
    def stage(run_id: str, stage: str, request: Request):
        return request.app.state.lab.stage(run_id, stage)

    @application.post("/api/lab/runs/{run_id}/stages/{stage}", status_code=202)
    async def start(run_id: str, stage: str, request: Request):
        if await request.body():
            raise HTTPException(status_code=422, detail="Stage commands are fixed; no request body is accepted.")
        return request.app.state.lab.start(run_id, stage)

    @application.post("/api/lab/runs/{run_id}/cancel")
    def cancel(run_id: str, request: Request):
        return request.app.state.lab.cancel(run_id)

    return application


app = create_app()
