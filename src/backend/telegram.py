"""DIP-73: Telegram alerts with the alert frame and a link to the alert page.

Once per NEW alert (the first forecast of an alert group) the notifier decides:
filtered (disabled / action / object class / score), rate_limited (N per sliding 60 s) or send.
Sending happens on a background thread, so video processing and alert ingestion never wait for
Telegram, and a failed delivery never breaks alert creation. Every decision is recorded in the
``telegram_deliveries`` table next to the alerts (``<alerts_root>/history.sqlite3``).

The bot token comes ONLY from ``MOVDET_TELEGRAM_BOT_TOKEN``. It is never stored, returned by the
API, logged or written to the delivery log; error codes never contain URLs or exception text.
"""
from __future__ import annotations

import json
import os
import queue
import sqlite3
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, Protocol
from urllib.parse import urlsplit

import cv2
import numpy as np
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .alert_models import Action

TOKEN_ENV = "MOVDET_TELEGRAM_BOT_TOKEN"
SETTINGS_FILE = "telegram.json"
DB_FILE = "history.sqlite3"  # the DIP-60 alert database; this module owns only its own table
API_ROOT = "https://api.telegram.org"
WINDOW_S = 60.0
MAX_EDGE = 1280
TIMEOUT_S = 5.0
QUEUE_SIZE = 32
Status = Literal["sent", "filtered", "rate_limited", "failed"]


def bot_token():
    token = os.environ.get(TOKEN_ENV, "").strip()
    return token or None


class TelegramSettings(BaseModel):
    """Persisted in ``<alerts_root>/telegram.json``. Contains no secret."""

    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    chat_id: str | None = Field(None, description="Test recipient: numeric chat ID or @channel name")
    actions: list[Action] = Field(default_factory=lambda: ["pickup", "handover"], min_length=1, max_length=2)
    object_classes: list[Literal["laptop", "backpack", "suitcase"]] = Field(
        default_factory=lambda: ["laptop", "backpack", "suitcase"], min_length=1, max_length=3)
    min_score: float = Field(0.0, ge=0, le=1, allow_inf_nan=False)
    max_per_minute: int = Field(5, ge=1, le=60)
    public_base_url: str | None = Field(None, max_length=200,
                                        description="MotionScope UI origin for alert links, e.g. http://127.0.0.1:5173")

    @field_validator("chat_id")
    @classmethod
    def _chat_id(cls, value):
        if value is None:
            return None
        value = value.strip()
        digits = value[1:] if value.startswith("-") else value
        name = value[1:] if value.startswith("@") else ""
        if not ((digits.isdigit() and 1 <= len(digits) <= 20)
                or (5 <= len(name) <= 32 and name.replace("_", "").isalnum() and name.isascii())):
            raise ValueError("chat_id must be a numeric chat ID or an @channel name")
        return value

    @field_validator("public_base_url")
    @classmethod
    def _base_url(cls, value):
        if value is None or not value.strip():
            return None
        value = value.strip().rstrip("/")
        parts = urlsplit(value)
        if (parts.scheme not in {"http", "https"} or not parts.hostname or parts.username or parts.password
                or parts.query or parts.fragment):
            raise ValueError("public_base_url must be an http(s) origin/path without credentials, query or fragment")
        return value

    @model_validator(mode="after")
    def _consistent(self):
        if len(set(self.actions)) != len(self.actions) or len(set(self.object_classes)) != len(self.object_classes):
            raise ValueError("Action/object selections must be unique")
        if self.enabled and self.chat_id is None:
            raise ValueError("chat_id is required when Telegram alerts are enabled")
        return self


def load_settings(root) -> TelegramSettings:
    path = Path(root) / SETTINGS_FILE
    try:
        return TelegramSettings.model_validate_json(path.read_bytes())
    except FileNotFoundError:
        return TelegramSettings()
    except (OSError, ValueError):
        return TelegramSettings()  # unreadable settings disable delivery instead of guessing a recipient


def save_settings(root, settings: TelegramSettings) -> None:
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".telegram-", suffix=".tmp", dir=root)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(settings.model_dump_json(indent=2) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, root / SETTINGS_FILE)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


# ---- transport -----------------------------------------------------------------------------
class TransportNetworkError(RuntimeError):
    """Connection/timeout problem; the request may be retried once."""


class Transport(Protocol):
    def call(self, token: str, method: str, fields: dict, photo: bytes | None, timeout: float) -> tuple[int, dict]:
        """Return (HTTP status, decoded JSON body); raise TransportNetworkError on network errors."""


class BotApiTransport:
    """Minimal Telegram Bot API client (sendMessage / sendPhoto) over urllib."""

    def call(self, token, method, fields, photo, timeout):
        url = f"{API_ROOT}/bot{token}/{method}"
        if photo is None:
            data = json.dumps(fields).encode()
            headers = {"Content-Type": "application/json"}
        else:
            boundary = uuid.uuid4().hex
            parts = []
            for key, value in fields.items():
                parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode())
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="photo"; filename="alert.jpg"\r\n'
                         "Content-Type: image/jpeg\r\n\r\n".encode() + photo + b"\r\n")
            parts.append(f"--{boundary}--\r\n".encode())
            data = b"".join(parts)
            headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
        request = urllib.request.Request(url, data=data, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.status, _json(response.read())
        except urllib.error.HTTPError as exc:  # its str()/url contain the token: never propagate them
            return exc.code, _json(exc.read() if exc.fp else b"")
        except (urllib.error.URLError, TimeoutError, OSError):
            raise TransportNetworkError("network_error") from None


def _json(raw):
    try:
        value = json.loads(raw or b"{}")
        return value if isinstance(value, dict) else {}
    except ValueError:
        return {}


# ---- delivery log --------------------------------------------------------------------------
class DeliveryLog:
    def __init__(self, root):
        self.root = Path(root)
        self.db_path = self.root / DB_FILE
        self._ready = False
        self._lock = threading.Lock()

    def connect(self):
        with self._lock:
            if not self._ready:
                self.root.mkdir(parents=True, exist_ok=True)
                with sqlite3.connect(self.db_path, timeout=5) as db:
                    db.execute("PRAGMA journal_mode=WAL")
                    db.executescript("""
                    CREATE TABLE IF NOT EXISTS telegram_deliveries (
                        seq INTEGER PRIMARY KEY AUTOINCREMENT, alert_id TEXT, kind TEXT NOT NULL,
                        status TEXT NOT NULL, reason TEXT, method TEXT, attempts INTEGER NOT NULL DEFAULT 0,
                        attempted_ts REAL NOT NULL, attempted_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS telegram_alert ON telegram_deliveries(alert_id, seq DESC);
                    CREATE INDEX IF NOT EXISTS telegram_window ON telegram_deliveries(status, attempted_ts);
                    """)
                self._ready = True
        db = sqlite3.connect(self.db_path, timeout=5, isolation_level=None)
        db.row_factory = sqlite3.Row
        return db

    def reserve(self, alert_id, kind, now_ts, limit):
        """Atomically (across threads and processes) take a slot in the sliding window.

        Returns the new row's seq (status 'sending'), or None after recording 'rate_limited'.
        """
        db = self.connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            used = db.execute("SELECT COUNT(*) FROM telegram_deliveries WHERE status IN ('sending','sent') "
                              "AND attempted_ts > ?", (now_ts - WINDOW_S,)).fetchone()[0]
            if used >= limit:
                self._insert(db, alert_id, kind, "rate_limited", f"limit_{limit}_per_minute", now_ts)
                db.commit()
                return None
            seq = self._insert(db, alert_id, kind, "sending", None, now_ts)
            db.commit()
            return seq
        finally:
            db.close()

    def record(self, alert_id, kind, status, reason, now_ts):
        db = self.connect()
        try:
            self._insert(db, alert_id, kind, status, reason, now_ts)
        finally:
            db.close()

    def finish(self, seq, status, reason, method, attempts):
        db = self.connect()
        try:
            db.execute("UPDATE telegram_deliveries SET status=?, reason=?, method=?, attempts=? WHERE seq=?",
                       (status, reason, method, attempts, seq))
        finally:
            db.close()

    @staticmethod
    def _insert(db, alert_id, kind, status, reason, now_ts):
        stamp = datetime.fromtimestamp(now_ts, timezone.utc).isoformat()
        cursor = db.execute("INSERT INTO telegram_deliveries(alert_id,kind,status,reason,attempted_ts,attempted_at) "
                            "VALUES (?,?,?,?,?,?)", (alert_id, kind, status, reason, now_ts, stamp))
        return cursor.lastrowid

    def list(self, *, alert_id=None, status=None, limit=50):
        clauses, args = [], []
        if alert_id is not None:
            clauses.append("alert_id=?")
            args.append(alert_id)
        if status is not None:
            clauses.append("status=?")
            args.append(status)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        db = self.connect()
        try:
            rows = db.execute("SELECT seq,alert_id,kind,status,reason,method,attempts,attempted_at "
                              f"FROM telegram_deliveries{where} ORDER BY seq DESC LIMIT ?", (*args, limit)).fetchall()
        finally:
            db.close()
        return [dict(row) for row in rows]


# ---- notifier ------------------------------------------------------------------------------
def frame_jpeg(frame):
    """JPEG bytes or a BGR image -> JPEG with the longest edge <= 1280 px, or None."""
    try:
        if isinstance(frame, (bytes, bytearray)):
            image = cv2.imdecode(np.frombuffer(bytes(frame), np.uint8), cv2.IMREAD_COLOR)
        else:
            image = frame
        if not isinstance(image, np.ndarray) or image.ndim != 3 or image.shape[2] != 3 or image.size == 0:
            return None
        h, w = image.shape[:2]
        scale = min(1.0, MAX_EDGE / max(h, w))
        if scale < 1:
            image = cv2.resize(image, (max(1, round(w * scale)), max(1, round(h * scale))), interpolation=cv2.INTER_AREA)
        ok, encoded = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 85])
        return encoded.tobytes() if ok else None
    except (cv2.error, ValueError, TypeError):
        return None


def filter_reason(alert, settings: TelegramSettings):
    forecast = alert["forecast"]
    if not settings.enabled:
        return "disabled"
    if forecast["action"] not in settings.actions:
        return "action_not_selected"
    if forecast["object_class"] not in settings.object_classes:
        return "object_class_not_selected"
    if forecast["score"] < settings.min_score:
        return "score_below_min"
    return None


def alert_link(alert, settings):
    return f"{settings.public_base_url}/#/alerts/{alert['id']}" if settings.public_base_url else None


def message_text(alert, settings):
    f = alert["forecast"]
    source = (f"file job {alert['run_id']}, video time {f['observation_time_s']:.1f} s" if alert["source_kind"] == "file"
              else f"camera {alert['source_id']}")
    link = alert_link(alert, settings)
    lines = [f"MotionScope alert: {f['action']} of {f['object_class']}",
             f"Source: {source}",
             f"Time: {f['issued_at']}",
             f"Model score: {f['score']:.2f} (not a probability), horizon {f['horizon_s']:g} s",
             f"Model: {f['model_version']}",
             f"Alert: {link}" if link else f"Alert ID: {alert['id']} (set public_base_url for a link)",
             "The evidence clip may still be encoding; the alert page shows its state."]
    return "\n".join(lines)


class TelegramNotifier:
    def __init__(self, root, *, transport: Transport | None = None, clock=time.time,
                 token_provider=bot_token, background=True, timeout=TIMEOUT_S):
        self.root = Path(root)
        self.log = DeliveryLog(self.root)
        self.transport = transport or BotApiTransport()
        self.clock, self.token_provider, self.timeout = clock, token_provider, timeout
        self.background = background
        self._queue = queue.Queue(maxsize=QUEUE_SIZE)
        self._thread = None
        self._start_lock = threading.Lock()
        self._closed = False

    # -- public --
    def settings(self) -> TelegramSettings:
        return load_settings(self.root)

    def submit(self, alert, frame=None) -> None:
        """Called once per new alert from the processing thread; never blocks, never raises."""
        try:
            if not self.background:
                self._deliver(alert, frame)
                return
            self._ensure_thread()
            self._queue.put_nowait((alert, frame))
        except queue.Full:
            self._safe_record(alert.get("id"), "failed", "queue_full")
        except Exception:
            self._safe_record(alert.get("id") if isinstance(alert, dict) else None, "failed", "notifier_error")

    def send_test(self) -> dict:
        settings = self.settings()
        token = self.token_provider()
        if token is None or settings.chat_id is None:
            return {"status": "failed", "reason": "token_missing" if token is None else "chat_id_missing"}
        seq = self.log.reserve(None, "test", self.clock(), settings.max_per_minute)
        if seq is None:
            return {"status": "rate_limited", "reason": f"limit_{settings.max_per_minute}_per_minute"}
        text = "MotionScope test message: Telegram alerts reach this recipient."
        status, reason, attempts = self._call(token, "sendMessage", {"chat_id": settings.chat_id, "text": text}, None)
        self.log.finish(seq, status, reason, "sendMessage", attempts)
        return {"status": status, "reason": reason}

    def drain(self, timeout=5.0) -> bool:
        """Wait until queued deliveries are processed (tests, shutdown)."""
        end = time.monotonic() + timeout
        with self._queue.all_tasks_done:
            while self._queue.unfinished_tasks:
                remaining = end - time.monotonic()
                if remaining <= 0:
                    return False
                self._queue.all_tasks_done.wait(remaining)
        return True

    def close(self, timeout=2.0) -> None:
        self.drain(timeout)
        self._closed = True

    # -- internals --
    def _ensure_thread(self):
        with self._start_lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="telegram-alerts", daemon=True)
                self._thread.start()

    def _run(self):
        while True:
            alert, frame = self._queue.get()
            try:
                self._deliver(alert, frame)
            except Exception:
                self._safe_record(alert.get("id"), "failed", "notifier_error")
            finally:
                self._queue.task_done()

    def _safe_record(self, alert_id, status, reason):
        try:
            self.log.record(alert_id, "alert", status, reason, self.clock())
        except (sqlite3.Error, OSError):
            pass  # the alert itself is already stored; delivery logging is best effort

    def _deliver(self, alert, frame):
        settings = self.settings()
        alert_id = alert["id"]
        reason = filter_reason(alert, settings)
        if reason is not None:
            self.log.record(alert_id, "alert", "filtered", reason, self.clock())
            return
        token = self.token_provider()
        if token is None:
            self.log.record(alert_id, "alert", "failed", "token_missing", self.clock())
            return
        seq = self.log.reserve(alert_id, "alert", self.clock(), settings.max_per_minute)
        if seq is None:
            return
        text = message_text(alert, settings)
        photo = frame_jpeg(frame) if frame is not None else None
        if photo is not None:
            method, fields = "sendPhoto", {"chat_id": settings.chat_id, "caption": text}
        else:
            method, fields = "sendMessage", {"chat_id": settings.chat_id, "text": text}
        status, error, attempts = self._call(token, method, fields, photo)
        if status == "sent" and photo is None:
            error = "frame_unavailable"  # delivered as text only
        self.log.finish(seq, status, error, method, attempts)

    def _call(self, token, method, fields, photo):
        """At most one retry, only for network errors; no retry on HTTP errors."""
        for attempt in (1, 2):
            try:
                status, body = self.transport.call(token, method, fields, photo, self.timeout)
            except TransportNetworkError:
                if attempt == 2:
                    return "failed", "network_error", attempt
                continue
            except Exception:
                return "failed", "transport_error", attempt
            if 200 <= status < 300 and body.get("ok", True):
                return "sent", None, attempt
            return "failed", f"http_{status}", attempt
        return "failed", "network_error", 2  # pragma: no cover


_NOTIFIERS: dict[str, TelegramNotifier] = {}
_NOTIFIERS_LOCK = threading.Lock()


def notifier_for(root) -> TelegramNotifier | None:
    """One notifier per alerts directory and process (API process, camera worker process)."""
    if root is None:
        return None
    key = str(Path(root).resolve())
    with _NOTIFIERS_LOCK:
        if key not in _NOTIFIERS:
            _NOTIFIERS[key] = TelegramNotifier(root)
        return _NOTIFIERS[key]


def register_notifier(root, notifier: TelegramNotifier) -> None:
    with _NOTIFIERS_LOCK:
        _NOTIFIERS[str(Path(root).resolve())] = notifier


def unregister_notifier(root) -> None:
    with _NOTIFIERS_LOCK:
        _NOTIFIERS.pop(str(Path(root).resolve()), None)
