"""Append-only local audit records with a verifiable SHA-256 hash chain.

This detects accidental alteration. A trusted local operator can rewrite files
and recompute hashes; this is neither authenticated identity nor tamper-proof storage.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta
from importlib import metadata
import json
import os
import platform
import subprocess
from pathlib import Path

from src.data.aa_cache import git_commit

ROOT = Path(__file__).resolve().parents[2]

INTEGRITY_NOTICE = "Local sequence/hash-chain verification detects accidental alteration; it does not authenticate identity or provide tamper-proof storage."


class JournalError(OSError):
    pass


def canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")


def inspect_journal(path: Path, run_id: str) -> dict:
    result = {"run_id": run_id, "verified": False, "validation_reason": "", "legacy_unverified": False,
              "integrity_notice": INTEGRITY_NOTICE, "entries": []}
    if not path.is_file():
        result.update(legacy_unverified=True, validation_reason="No journal exists for this legacy run. Earlier history cannot be reconstructed; create a new run for audited execution.")
        return result
    previous = None
    try:
        with path.open(encoding="utf-8") as handle:
            for number, line in enumerate(handle, 1):
                if not line.endswith("\n"):
                    raise ValueError(f"Journal line {number} is incomplete.")
                entry = json.loads(line)
                if not isinstance(entry, dict):
                    raise ValueError(f"Journal line {number} is not a JSON object.")
                result["entries"].append(entry)
                required = {"seq", "timestamp_utc", "event", "stage", "attempt", "status", "run_id",
                            "reported_initiator", "metadata", "previous_hash", "event_hash"}
                if not required <= entry.keys():
                    raise ValueError(f"Journal line {number} is missing required fields.")
                if type(entry["seq"]) is not int or entry["seq"] != number or entry["run_id"] != run_id:
                    raise ValueError(f"Journal sequence/run identity mismatch at line {number}.")
                if number == 1 and entry["event"] != "run_created":
                    raise ValueError("The journal does not begin with run_created; earlier history is unverified.")
                timestamp = datetime.fromisoformat(entry["timestamp_utc"].replace("Z", "+00:00"))
                if timestamp.utcoffset() != timedelta(0):
                    raise ValueError(f"Journal timestamp is not UTC at line {number}.")
                if type(entry["attempt"]) is not int or entry["attempt"] < 0 or not isinstance(entry["metadata"], dict):
                    raise ValueError(f"Journal attempt/metadata schema mismatch at line {number}.")
                if entry["previous_hash"] != previous:
                    raise ValueError(f"Journal previous_hash mismatch at line {number}.")
                if not isinstance(entry["reported_initiator"], dict) or entry["reported_initiator"].get("authenticated") is not False:
                    raise ValueError(f"Journal initiator is not explicitly self-reported at line {number}.")
                body = {key: value for key, value in entry.items() if key != "event_hash"}
                expected = hashlib.sha256(canonical(body)).hexdigest()
                if entry["event_hash"] != expected:
                    raise ValueError(f"Journal event_hash mismatch at line {number}.")
                previous = expected
        if not result["entries"]:
            raise ValueError("Journal is empty; no creation record exists. History must not be reset.")
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        result["validation_reason"] = str(exc)
        return result
    result.update(verified=True, validation_reason="Sequence, run identity and SHA-256 links verified. " + INTEGRITY_NOTICE)
    return result


def append_event(path: Path, run_id: str, body: dict, *, new_run=False) -> dict:
    # The caller holds the service lock across append and the associated state update.
    checked = inspect_journal(path, run_id)
    if new_run and not path.exists() and body["event"] == "run_created":
        entries = []
    elif not checked["verified"]:
        raise JournalError(checked["validation_reason"])
    else:
        entries = checked["entries"]
    entry = {**body, "seq": len(entries) + 1, "run_id": run_id,
             "previous_hash": entries[-1]["event_hash"] if entries else None}
    entry["event_hash"] = hashlib.sha256(canonical(entry)).hexdigest()
    encoded = canonical(entry) + b"\n"
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        if os.write(descriptor, encoded) != len(encoded):
            raise JournalError("Incomplete audit journal write; storage must be repaired before any new stage.")
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    return entry


def verify_anchor(checked: dict, anchor: dict | None) -> dict:
    if not checked["verified"]:
        return checked
    if not isinstance(anchor, dict) or set(anchor) != {"seq", "event_hash"}:
        checked.update(verified=False, legacy_unverified=True,
                       validation_reason="No persisted journal head exists for this legacy run; earlier history is unverified. Create a new run for audited execution.")
        return checked
    latest = checked["entries"][-1]
    if anchor != {"seq": latest["seq"], "event_hash": latest["event_hash"]}:
        checked.update(verified=False, validation_reason="Journal head differs from persisted run state: records may be missing, unexpected, or not committed after a crash. Create a new run or review the local files; history will not be silently reset.")
    return checked


def runtime_versions() -> dict:
    packages = {}
    for package in ("fastapi", "pydantic", "uvicorn", "numpy", "torch", "jsonschema"):
        try:
            packages[package] = metadata.version(package)
        except metadata.PackageNotFoundError:
            packages[package] = "not_installed"
    try:
        status = subprocess.run(["git", "status", "--porcelain", "--untracked-files=normal"], cwd=ROOT,
                                capture_output=True, text=True, check=True)
        dirty = bool(status.stdout.strip())
    except (OSError, subprocess.CalledProcessError):
        dirty = None
    paths = set(ROOT.glob("src/**/*.py")) | set(ROOT.glob("n8n/*.py")) | set(ROOT.glob("n8n/workflows/*.json"))
    digest = hashlib.sha256()
    for path in sorted(paths):
        relative = path.relative_to(ROOT).as_posix().encode("utf-8")
        content = path.read_bytes()
        digest.update(len(relative).to_bytes(8, "big"))
        digest.update(relative)
        digest.update(len(content).to_bytes(8, "big"))
        digest.update(content)
    return {"git_commit": git_commit(), "git_dirty": dirty,
            "source_fingerprint": {"sha256": digest.hexdigest(), "file_count": len(paths),
                                   "scope": ["src/**/*.py", "n8n/*.py", "n8n/workflows/*.json"]},
            "python": {"version": platform.python_version(), "implementation": platform.python_implementation()},
            "packages": packages}
