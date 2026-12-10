"""SQLite alert history, atomic grouping and immutable first forecasts (DIP-60)."""
from __future__ import annotations

import base64
import hashlib
import json
import re
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

import jsonschema

from .alert_models import AlertResource, AlertSettings, ClipInfo, ConfirmationUpdate, aware_time

ROOT = Path(__file__).resolve().parents[2]
ALERT_ID = re.compile(r"[a-f0-9]{32}\Z")


class AlertStorageError(RuntimeError):
    def __init__(self):
        super().__init__("alert_storage_unavailable")


class ReviewConflict(RuntimeError):
    pass


def now():
    return datetime.now(timezone.utc).isoformat()


def dump(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))


def read_body(value):
    try:
        body = json.loads(value)
        AlertResource.model_validate(body)
        return body
    except (ValueError, TypeError):
        raise AlertStorageError() from None


@lru_cache(maxsize=1)
def forecast_validator():
    schema = json.loads((ROOT / "docs/schemas/action-anticipation/runtime-forecast.schema.json").read_text())
    schema.pop("oneOf")
    schema["$ref"] = "#/$defs/forecast"
    return jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker())


def selected(record, policy, *, _allow_test_fixture=False):
    if record.get("state") != "forecast" or record.get("action") not in policy.actions:
        return False
    if record.get("artifact_purpose") != "trained" and not _allow_test_fixture:
        return False
    forecast_validator().validate(record)
    dump(record)  # Reject non-finite floats before touching persistent state.
    aware_time(record["issued_at"])
    remaining = record["remaining_horizon_s"]
    return (not record["data_quality"] and record["object_class"] in policy.object_classes
            and record["score"] >= max(record["threshold"], policy.min_score)
            and (remaining is None or remaining > 0)
            and (record["action"] != "handover" or len(record["person_ids"]) == 2))


class AlertStore:
    def __init__(self, root):
        self.root = Path(root)
        self.db_path = self.root / "history.sqlite3"
        self._initialized = False
        self._schema_lock = threading.RLock()

    def _prepare(self):
        with self._schema_lock:
            if self._initialized:
                return
            self.root.mkdir(parents=True, exist_ok=True)
            with sqlite3.connect(self.db_path, timeout=0.25) as db:
                db.execute("PRAGMA journal_mode=WAL")
                db.executescript("""
                CREATE TABLE IF NOT EXISTS alerts (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE,
                    group_key TEXT NOT NULL, observation_s REAL NOT NULL,
                    issued_us INTEGER NOT NULL, source_kind TEXT NOT NULL,
                    run_id TEXT NOT NULL, source_id TEXT NOT NULL, action TEXT NOT NULL,
                    object_class TEXT NOT NULL, model_version TEXT NOT NULL,
                    score REAL NOT NULL, confirmation TEXT NOT NULL, clip_state TEXT NOT NULL,
                    body TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS alert_group ON alerts(group_key, seq DESC);
                CREATE INDEX IF NOT EXISTS alert_history ON alerts(issued_us DESC, id DESC);
                CREATE INDEX IF NOT EXISTS alert_source ON alerts(source_kind, run_id);
                """)
            self._initialized = True

    @contextmanager
    def connection(self):
        db = None
        try:
            self._prepare()
            db = sqlite3.connect(self.db_path, timeout=0.25, isolation_level=None)
            db.row_factory = sqlite3.Row
            yield db
        except (sqlite3.Error, OSError, json.JSONDecodeError):
            raise AlertStorageError() from None
        finally:
            if db is not None:
                db.close()

    def ingest(self, record, policy: AlertSettings, source_kind, run_id, *, _allow_test_fixture=False):
        if not policy.enabled or not selected(record, policy, _allow_test_fixture=_allow_test_fixture):
            return None
        if source_kind not in {"file", "camera"} or not isinstance(run_id, str) or not 1 <= len(run_id) <= 128:
            raise ValueError("Invalid internal alert source")
        policy_data = policy.model_dump()
        policy_version = "alert-group-v1:" + hashlib.sha256(dump(policy_data).encode()).hexdigest()[:16]
        identity = [source_kind, run_id, record["source_id"], record["object_id"],
                    sorted(record["person_ids"]), record["action"], record["horizon_s"],
                    record["model_version"], record["weights_sha256"], policy_version]
        identity.extend((record["threshold"], record["schema_version"], record["artifact_purpose"]))
        key = hashlib.sha256(dump(identity).encode()).hexdigest()
        t = record["observation_time_s"]
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM alerts WHERE group_key=? ORDER BY seq DESC LIMIT 1", (key,)).fetchone()
            previous = read_body(row["body"]) if row else None
            # Workers emit ordered prefixes. Replays/out-of-order rows never create new alerts.
            if previous and (t <= row["observation_s"] or record["frame_id"] <= previous["last_forecast"]["frame_id"]):
                db.rollback()
                return None
            created = not row or t - row["observation_s"] > policy.grouping_window_s + 1e-9
            latest = {k: record[k] for k in ("forecast_id", "frame_id", "observation_time_s", "issued_at", "score")}
            if created:
                alert_id = uuid.uuid5(uuid.NAMESPACE_URL, key + record["forecast_id"]).hex
                stamp = now()
                body = {"id": alert_id, "source_kind": source_kind, "run_id": run_id,
                        "source_id": record["source_id"], "forecast": json.loads(dump(record)),
                        "last_forecast": latest, "forecast_count": 1, "peak_score": record["score"],
                        "policy_version": policy_version, "policy": policy_data,
                        "confirmation": {"status": "unreviewed", "revision": 0,
                                         "reviewed_at": None, "reviewer": None, "note": None},
                        "review_history": [], "created_at": stamp, "updated_at": stamp,
                        "clip": ClipInfo(state="pending" if policy.save_clips else "disabled",
                                         requested_start_s=max(0.0, t - policy.pre_roll_s),
                                         requested_end_s=t + policy.post_roll_s).model_dump()}
                db.execute("""INSERT INTO alerts(id,group_key,observation_s,issued_us,source_kind,run_id,
                    source_id,action,object_class,model_version,score,confirmation,clip_state,body)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (alert_id, key, t, round(aware_time(record["issued_at"]).timestamp() * 1e6),
                     source_kind, run_id, record["source_id"], record["action"], record["object_class"],
                     record["model_version"], record["score"], "unreviewed", body["clip"]["state"], dump(body)))
            else:
                body = previous
                body.update(last_forecast=latest, forecast_count=body["forecast_count"] + 1,
                            peak_score=max(body["peak_score"], record["score"]), updated_at=now())
                if body["clip"]["state"] == "pending":
                    cap = body["forecast"]["observation_time_s"] - policy.pre_roll_s + policy.max_clip_s
                    body["clip"]["requested_end_s"] = min(t + policy.post_roll_s, cap)
                db.execute("UPDATE alerts SET observation_s=?,body=? WHERE id=?", (t, dump(body), body["id"]))
            db.commit()
            return {"alert": body, "created": created}

    def get(self, alert_id):
        if not isinstance(alert_id, str) or ALERT_ID.fullmatch(alert_id) is None:
            return None
        with self.connection() as db:
            row = db.execute("SELECT body FROM alerts WHERE id=?", (alert_id,)).fetchone()
            return read_body(row[0]) if row else None

    def update_clip(self, alert_id, **changes):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT body FROM alerts WHERE id=?", (alert_id,)).fetchone()
            if not row:
                raise KeyError(alert_id)
            body = read_body(row[0])
            body["clip"] = ClipInfo.model_validate({**body["clip"], **changes}).model_dump()
            body["updated_at"] = now()
            db.execute("UPDATE alerts SET clip_state=?,body=? WHERE id=?", (body["clip"]["state"], dump(body), alert_id))
            db.commit()

    def confirm(self, alert_id, update: ConfirmationUpdate):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT body FROM alerts WHERE id=?", (alert_id,)).fetchone()
            if not row:
                raise KeyError(alert_id)
            body = read_body(row[0])
            if update.expected_revision != body["confirmation"]["revision"]:
                raise ReviewConflict("confirmation_revision_conflict")
            review = {"status": update.status, "revision": update.expected_revision + 1,
                      "reviewed_at": now(), "reviewer": update.reviewer, "note": update.note}
            body["confirmation"] = review
            body["review_history"].append(review)
            body["updated_at"] = now()
            db.execute("UPDATE alerts SET confirmation=?,body=? WHERE id=?", (update.status, dump(body), alert_id))
            db.commit()
            return body

    def page(self, filters=None, *, limit=50, cursor=None):
        filters = {k: v for k, v in (filters or {}).items() if v is not None}
        if not 1 <= limit <= 100:
            raise ValueError("limit must be 1..100")
        clauses, args = [], []
        for key, value in filters.items():
            if key in {"source_kind", "source_id", "run_id", "action", "object_class", "model_version", "confirmation", "clip_state"}:
                clauses.append(f"{key}=?")
            elif key == "min_score":
                clauses.append("score>=?")
            elif key in {"since", "until"}:
                clauses.append("issued_us" + (">=?" if key == "since" else "<=?"))
                value = round(aware_time(value).timestamp() * 1e6)
            else:
                raise ValueError("Unsupported alert filter")
            args.append(value)
        query_hash = hashlib.sha256(dump([clauses, args]).encode()).hexdigest()[:24]
        with self.connection() as db:
            if cursor:
                try:
                    if len(cursor) > 512:
                        raise ValueError()
                    token = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
                    if (set(token) != {"snapshot", "issued_us", "id", "query"}
                            or token["query"] != query_hash or ALERT_ID.fullmatch(token["id"]) is None
                            or any(type(token[k]) is not int or token[k] < 0 for k in ("snapshot", "issued_us"))):
                        raise ValueError()
                except (ValueError, TypeError, KeyError, UnicodeError):
                    raise ValueError("Invalid cursor or changed filters") from None
                snapshot = token["snapshot"]
                clauses.append("(issued_us < ? OR (issued_us=? AND id<?))")
                args.extend((token["issued_us"], token["issued_us"], token["id"]))
            else:
                snapshot = db.execute("SELECT COALESCE(MAX(seq),0) FROM alerts").fetchone()[0]
            clauses.append("seq<=?")
            rows = db.execute("SELECT id,issued_us,body FROM alerts WHERE " + " AND ".join(clauses)
                              + " ORDER BY issued_us DESC,id DESC LIMIT ?", [*args, snapshot, limit + 1]).fetchall()
            bodies = [read_body(r["body"]) for r in rows[:limit]]
        next_cursor = None
        if len(rows) > limit:
            tail = rows[limit - 1]
            payload = {"snapshot": snapshot, "issued_us": tail["issued_us"], "id": tail["id"], "query": query_hash}
            next_cursor = base64.urlsafe_b64encode(dump(payload).encode()).decode().rstrip("=")
        return {"schema_version": "alerts-v1", "alerts": bodies,
                "next_cursor": next_cursor}

    def interrupt_pending(self, *, source_kind=None, run_id=None):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute("SELECT body FROM alerts WHERE clip_state IN ('pending','encoding')").fetchall()
            for row in rows:
                body = read_body(row[0])
                if source_kind is not None and (body["source_kind"], body["run_id"]) != (source_kind, run_id):
                    continue
                body["clip"].update(state="interrupted", url=None, error_code="source_or_server_stopped")
                db.execute("UPDATE alerts SET clip_state='interrupted',body=? WHERE id=?", (dump(body), body["id"]))
            db.commit()

    def clip_path(self, alert_id):
        if ALERT_ID.fullmatch(alert_id) is None:
            raise KeyError(alert_id)
        return self.root / "clips" / f"{alert_id}.mp4"
