"""API data models. They define the OpenAPI contract (docs/api/openapi.json)."""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from .alert_models import AlertSettings

DEFAULT_CLASSES = ["person", "car", "bicycle", "motorcycle", "bus", "truck"]


class MotionSettings(BaseModel):
    """ADR-0003: moving = centre travels at least `min_displacement_px` within `window_frames`."""

    model_config = ConfigDict(extra="forbid")
    min_displacement_px: float = Field(25.0, gt=0, le=10_000)
    window_frames: int = Field(15, ge=1, le=1_000)


class FeatureSettings(BaseModel):
    """DIP-52: opt-in pose/features; all histories have explicit memory limits."""

    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    pose_model: Literal["yolo11n-pose.pt"] = "yolo11n-pose.pt"
    pose_confidence: float = Field(0.25, gt=0, le=1, allow_inf_nan=False)
    keypoint_confidence: float = Field(0.5, gt=0, le=1, allow_inf_nan=False)
    sample_hz: float = Field(10.0, ge=1, le=30, allow_inf_nan=False)
    history_s: float = Field(3.0, ge=1, le=10, allow_inf_nan=False)
    max_gap_s: float = Field(0.5, gt=0, le=5, allow_inf_nan=False)
    target_classes: list[Literal["laptop", "backpack", "suitcase"]] = Field(
        default_factory=lambda: ["laptop", "backpack", "suitcase"], min_length=1, max_length=3)


class AnticipationSettings(BaseModel):
    """DIP-58: only installed model IDs; no client-supplied paths or test weights.

    DIP-69: model_id=None uses the registry's active model, resolved once when the job or camera
    session starts (falls back to action-gru-v1 when no model has been activated).
    """

    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    model_id: str | None = Field(None, min_length=1, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$",
                                 description="Installed model ID; null = the active model (DIP-69)")
    device: Literal["cpu", "mps", "cuda:0"] = "cpu"
    horizons_s: list[float] = Field(default_factory=lambda: [1.0], min_length=1, max_length=3)

    @field_validator("horizons_s")
    @classmethod
    def _horizons(cls, values):
        if len(set(values)) != len(values) or any(v not in (0.5, 1.0, 2.0) for v in values):
            raise ValueError("horizons_s must be a unique subset of 0.5, 1 and 2 seconds")
        return values


class AnalysisSettings(BaseModel):
    """FR-02: analysis settings. Omitted fields get defaults; out-of-range values are rejected."""

    model_config = ConfigDict(extra="forbid")
    classes: list[str] = Field(default_factory=lambda: list(DEFAULT_CLASSES), min_length=1, max_length=80)
    confidence: float = Field(0.35, ge=0.05, le=0.95)
    tracker: Literal["bytetrack", "botsort"] = "bytetrack"
    backend: Literal["yolo", "mog2"] = Field("yolo", description="yolo = main pipeline, mog2 = baseline B0")
    single_object_class: Literal["laptop", "backpack", "suitcase"] | None = Field(
        None, description="File analysis only. Reuse one object identity when the recording contains one item of this class.")
    motion: MotionSettings = Field(default_factory=MotionSettings)
    features: FeatureSettings = Field(default_factory=FeatureSettings)
    anticipation: AnticipationSettings = Field(default_factory=AnticipationSettings)
    alerts: AlertSettings = Field(default_factory=AlertSettings)

    @model_validator(mode="after")
    def _feature_inputs(self):
        if self.single_object_class is not None and (
            self.backend != "yolo" or self.single_object_class not in self.classes
        ):
            raise ValueError("single_object_class must be a selected class in a YOLO analysis")
        if self.alerts.enabled and not self.anticipation.enabled:
            raise ValueError("alerts require anticipation.enabled=true")
        if self.anticipation.enabled and not self.features.enabled:
            raise ValueError("anticipation requires features.enabled=true")
        if self.features.enabled:
            if self.backend != "yolo":
                raise ValueError("features require backend=yolo")
            if "person" not in self.classes or not set(self.classes).intersection(self.features.target_classes):
                raise ValueError("features require classes containing person and at least one target object")
        return self

    @field_validator("classes")
    @classmethod
    def _clean_classes(cls, value: list[str]) -> list[str]:
        cleaned = []
        for name in value:
            name = name.strip().lower()
            if not name or len(name) > 40:
                raise ValueError("class names must be 1-40 characters")
            if name not in cleaned:
                cleaned.append(name)
        return cleaned


class JobStatus(str, Enum):
    queued = "queued"
    running = "running"
    done = "done"
    failed = "failed"
    cancelled = "cancelled"


TERMINAL = {JobStatus.done, JobStatus.failed, JobStatus.cancelled}


class JobSummary(BaseModel):
    frames: int
    fps: float
    tracks_total: int
    tracks_moving: int


class ResolvedModel(BaseModel):
    """DIP-69: the GRU artifact a job/camera session was started with."""

    model_config = ConfigDict(protected_namespaces=())
    model_id: str
    model_version: str
    weights_sha256: str


class Job(BaseModel):
    id: str
    status: JobStatus
    progress: float = Field(0.0, ge=0, le=1, description="0..1, never decreases")
    error: str | None = None
    filename: str
    size_bytes: int
    created_at: datetime
    updated_at: datetime
    settings: AnalysisSettings
    summary: JobSummary | None = None
    anticipation_model: ResolvedModel | None = None
    frames_decoded: int | None = Field(None, description="DIP-80: frames the decoder returned (pipeline jobs)")
    frames_declared: int | None = Field(None, description="DIP-80: container frame count; null when unknown")


class JobList(BaseModel):
    jobs: list[Job]


class Track(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    id: int
    class_name: str = Field(alias="class")
    first_frame: int
    last_frame: int
    moving: bool | None = None
    displacement_px: float | None = None
    boxes: list[list[int]] = Field(description="[frame, x, y, w, h] per observation")
    display_label: str | None = None


class TracksResponse(BaseModel):
    job_id: str
    fps: float
    frames: int
    width: int
    height: int
    tracks: list[Track]


class Health(BaseModel):
    status: Literal["ok"] = "ok"
    processor: str
