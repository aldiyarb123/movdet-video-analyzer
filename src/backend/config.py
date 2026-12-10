"""Backend settings, read from environment variables (see .env.example)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ALLOWED_EXTENSIONS = (".mp4", ".avi", ".mov", ".mkv")
ALLOWED_CONTENT_TYPES = ("video/", "application/octet-stream")


@dataclass(frozen=True)
class Settings:
    data_dir: Path = field(default_factory=lambda: Path(os.environ.get("MOVDET_DATA_DIR", "data")))
    max_upload_mb: int = field(default_factory=lambda: int(os.environ.get("MOVDET_MAX_UPLOAD_MB", "2048")))
    # "stub" fakes the analysis (for API and UI work); "pipeline" runs src/vision/pipeline.py.
    processor: str = field(default_factory=lambda: os.environ.get("MOVDET_PROCESSOR", "stub"))
    camera_sources_path: Path = field(default_factory=lambda: Path(os.environ.get(
        "MOVDET_CAMERA_SOURCES", "config/cameras.local.json")))
    camera_allowed_origins: tuple[str, ...] = field(default_factory=lambda: tuple(
        x.strip() for x in os.environ.get("MOVDET_CAMERA_ALLOWED_ORIGINS",
            "http://localhost:5173,http://127.0.0.1:5173,http://localhost:8000,http://127.0.0.1:8000,"
            "http://localhost:8080,http://127.0.0.1:8080").split(",") if x.strip()))
    camera_ack_timeout_s: float = 5.0
    camera_send_timeout_s: float = 1.0
    anticipation_models_root: Path = field(default_factory=lambda: Path(os.environ.get(
        "MOVDET_ANTICIPATION_MODELS", "models/anticipation")))

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024
