"""Public camera API models and private server-side source registry (DIP-56)."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .schemas import AnalysisSettings, ResolvedModel


@dataclass(frozen=True)
class CameraSource:
    id: str
    kind: str
    label: str = "Camera"
    device: int = 0
    url: str | None = field(default=None, repr=False)

    def __post_init__(self):
        if self.kind == "webcam":
            if isinstance(self.device, bool) or not isinstance(self.device, int) or self.device < 0:
                raise ValueError("Invalid webcam device")
        elif self.kind == "rtsp":
            try:
                if not isinstance(self.url, str):
                    raise ValueError()
                parsed = urlsplit(self.url)
                valid = parsed.scheme in ("rtsp", "rtsps") and bool(parsed.hostname)
            except ValueError:
                valid = False
            if not valid:
                raise ValueError("Invalid RTSP source configuration")
        else:
            raise ValueError("Unsupported camera source kind")

    def public(self) -> dict:
        return {"id": self.id, "kind": self.kind, "label": self.label}


def load_camera_sources(path: Path | None) -> dict[str, CameraSource]:
    sources = {"webcam-0": CameraSource("webcam-0", "webcam", "Local webcam")}
    if path is None or not path.exists():
        return sources
    try:
        entries = json.loads(path.read_text())
        if not isinstance(entries, dict) or len(entries) > 32:
            raise ValueError()
        for source_id, entry in entries.items():
            if (not isinstance(source_id, str) or not 1 <= len(source_id) <= 64
                    or not all(c.isascii() and (c.isalnum() or c in "_.-") for c in source_id)):
                raise ValueError()
            sources[source_id] = CameraSource(id=source_id, **entry)
    except (OSError, ValueError, TypeError):
        # Neither URL userinfo nor malformed JSON fragments may reach logs/API errors.
        raise ValueError("Invalid camera source registry; check its private JSON configuration") from None
    return sources


class CameraStart(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    settings: AnalysisSettings = Field(default_factory=lambda: AnalysisSettings(
        classes=["person", "laptop", "backpack", "suitcase"]))
    device: Literal["cpu", "mps", "cuda:0"] = "cpu"
    capture_width: int = Field(640, ge=160, le=3840)
    capture_height: int = Field(480, ge=120, le=2160)
    preview_max_edge: int = Field(960, ge=160, le=1920)
    jpeg_quality: int = Field(75, ge=30, le=95)
    max_frame_age_s: float = Field(0.75, ge=0.1, le=10, allow_inf_nan=False)
    open_timeout_s: float = Field(3.0, ge=0.1, le=10, allow_inf_nan=False)
    read_timeout_s: float = Field(1.5, ge=0.1, le=10, allow_inf_nan=False)
    reconnect_min_s: float = Field(0.25, ge=0.05, le=5, allow_inf_nan=False)
    reconnect_max_s: float = Field(5.0, ge=0.1, le=30, allow_inf_nan=False)

    @model_validator(mode="after")
    def _live_options(self):
        if self.settings.backend != "yolo":
            raise ValueError("Camera processing requires backend=yolo")
        if self.reconnect_max_s < self.reconnect_min_s:
            raise ValueError("reconnect_max_s must be >= reconnect_min_s")
        return self


class CameraMetrics(BaseModel):
    captured_frames: int = 0
    processed_frames: int = 0
    inferred_frames: int = 0
    dropped_capture_frames: int = 0
    dropped_stale_frames: int = 0
    dropped_output_frames: int = 0
    read_failures: int = 0
    reconnects: int = 0
    capture_fps: float = 0.0
    processing_fps: float = 0.0
    pipeline_latency_ms: float | None = None
    pipeline_p95_ms: float | None = None
    last_frame_age_ms: float | None = None
    ack_samples: int = 0
    ack_latency_ms: float | None = None
    ack_p95_ms: float | None = None


CameraState = Literal["starting", "connecting", "streaming", "reconnecting", "stopping", "stopped", "failed"]


class CameraStatus(BaseModel):
    id: str
    source_id: str
    status: CameraState
    connection_id: int = 0
    error_code: str | None = None
    stale: bool = True
    has_frame: bool = False
    forced_stop: bool = False
    settings: CameraStart
    metrics: CameraMetrics = Field(default_factory=CameraMetrics)
    anticipation_model: ResolvedModel | None = None


class CameraList(BaseModel):
    cameras: list[CameraStatus]


class CameraSourceInfo(BaseModel):
    id: str
    kind: Literal["webcam", "rtsp"]
    label: str


class CameraSources(BaseModel):
    sources: list[CameraSourceInfo]
