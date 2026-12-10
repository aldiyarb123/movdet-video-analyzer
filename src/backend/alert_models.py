"""Versioned alert selection and history resources (DIP-60)."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Action = Literal["pickup", "handover"]
ReviewState = Literal["unreviewed", "confirmed", "rejected", "uncertain"]


class AlertSettings(BaseModel):
    """Opt in to persistent alerts and video recording; model thresholds still apply."""
    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    actions: list[Action] = Field(default_factory=lambda: ["pickup", "handover"], min_length=1, max_length=2)
    object_classes: list[Literal["laptop", "backpack", "suitcase"]] = Field(
        default_factory=lambda: ["laptop", "backpack", "suitcase"], min_length=1, max_length=3)
    min_score: float = Field(0.0, ge=0, le=1, allow_inf_nan=False)
    grouping_window_s: float = Field(1.0, ge=0.1, le=5, allow_inf_nan=False)
    save_clips: bool = True
    pre_roll_s: float = Field(3.0, ge=0, le=10, allow_inf_nan=False)
    post_roll_s: float = Field(3.0, ge=0, le=10, allow_inf_nan=False)
    max_clip_s: float = Field(20.0, ge=1, le=30, allow_inf_nan=False)

    @model_validator(mode="after")
    def _clip_range(self):
        if self.max_clip_s < self.pre_roll_s + self.post_roll_s:
            raise ValueError("max_clip_s must cover pre_roll_s + post_roll_s")
        if len(set(self.actions)) != len(self.actions) or len(set(self.object_classes)) != len(self.object_classes):
            raise ValueError("Alert action/object selections must be unique")
        return self


class Confirmation(BaseModel):
    status: ReviewState = "unreviewed"
    revision: int = 0
    reviewed_at: str | None = None
    reviewer: str | None = None
    note: str | None = None


class ConfirmationUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: ReviewState
    expected_revision: int = Field(ge=0)
    reviewer: str = Field(min_length=1, max_length=80)
    note: str = Field(default="", max_length=2000)

    @field_validator("reviewer")
    @classmethod
    def _reviewer(cls, value):
        if not value.strip():
            raise ValueError("reviewer cannot be blank")
        return value.strip()


class ClipInfo(BaseModel):
    state: Literal["pending", "encoding", "ready", "partial", "disabled", "failed", "interrupted", "missing"]
    url: str | None = None
    error_code: str | None = None
    requested_start_s: float
    requested_end_s: float
    start_s: float | None = None
    end_s: float | None = None
    pre_roll_complete: bool = False
    post_roll_complete: bool = False
    fps: float | None = None
    frames: int = 0
    width: int | None = None
    height: int | None = None
    sample_timestamps_s: list[float] = Field(default_factory=list)
    gaps_s: list[list[float]] = Field(default_factory=list)
    codec: str | None = None


class AlertResource(BaseModel):
    id: str
    source_kind: Literal["file", "camera"]
    run_id: str
    source_id: str
    forecast: dict[str, Any] = Field(description="Immutable first runtime-forecast.schema.json record, including its original issued_at.")
    last_forecast: dict[str, Any]
    forecast_count: int
    peak_score: float
    policy_version: str
    policy: AlertSettings
    confirmation: Confirmation
    review_history: list[dict[str, Any]]
    clip: ClipInfo
    created_at: str
    updated_at: str


class AlertPage(BaseModel):
    schema_version: Literal["alerts-v1"] = "alerts-v1"
    alerts: list[AlertResource]
    next_cursor: str | None


def aware_time(value: str | datetime) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("Timestamp must include a timezone")
    return parsed
