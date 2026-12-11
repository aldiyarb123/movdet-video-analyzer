"""Persistent single-worker stage runner for a trusted, loopback-only ML lab."""
from __future__ import annotations

import copy
import json
import os
import signal
import subprocess
import sys
import threading
import uuid
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from src.orchestration.worker import ROOT, input_fingerprint, read_json, real_readiness, sha256, write_json
from src.orchestration.journal import JournalError, append_event, inspect_journal, runtime_versions, verify_anchor

STAGES = ("validate_dataset", "build_cache", "benchmark", "train_gru", "inspect_results")
DEPENDENCIES = {name: STAGES[:index] for index, name in enumerate(STAGES)}
ACTIVE = {"queued", "running"}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class LabConflict(Exception):
    def __init__(self, stage):
        self.stage = stage


class LabStorageError(Exception):
    def __init__(self, run_id, stage, reason):
        self.run_id, self.stage, self.reason = run_id, stage, reason
        super().__init__(reason)


class LabService:
    def __init__(self, root: Path, *, data_config: str | None = None, timeout_s: int = 3600):
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.data_config = str(Path(data_config).expanduser().resolve()) if data_config else None
        self.timeout_s = max(1, min(int(timeout_s), 86400))
        self.lock = threading.RLock()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="motionscope-lab")
        self.active: tuple[str, str] | None = None
        self.process: subprocess.Popen | None = None
        self.stopping = False
        self.audit_failures = {}
        self.cancel_requests = set()
        self._recover()

    def _dir(self, run_id: str) -> Path:
        # IDs are generated here; never accept paths supplied by HTTP.
        if len(run_id) != 32 or any(c not in "0123456789abcdef" for c in run_id):
            raise KeyError(run_id)
        directory = self.root / run_id
        if not (directory / "run.json").is_file():
            raise KeyError(run_id)
        return directory

    def _state(self, run_id):
        state = read_json(self._dir(run_id) / "run.json")
        if run_id in self.audit_failures:
            name, reason = self.audit_failures[run_id]
            state.update(audit_error=reason, status="blocked")
            if name:
                state["stages"][name].update(status="blocked", reason=reason)
        return state

    def _save(self, state):
        path = self._dir(state["id"]) / "run.json"
        temporary = path.with_suffix(".tmp")
        write_json(temporary, state)
        temporary.replace(path)

    def _audit_failure(self, state, name, exc):
        reason = self._redact(f"Audit journal is unavailable: {exc}. Restore writable, intact audit storage or create a new run; no new stage can execute for this run.", state["id"])
        state["audit_error"] = reason
        state["status"] = "blocked"
        if name:
            state["stages"][name].update(status="blocked", reason=reason)
        self.audit_failures[state["id"]] = (name, reason)
        try:
            self._save(state)
        except OSError:
            # Keep the failure visible in memory if the whole volume is unwritable.
            # Every later append also verifies storage, so execution stays closed.
            pass
        return LabStorageError(state["id"], name, reason)

    def _event(self, state, event, name=None, *, metadata=None, new_run=False, status=None):
        if state.get("audit_error"):
            raise LabStorageError(state["id"], name, state["audit_error"])
        stage = state["stages"].get(name, {})
        body = {"timestamp_utc": now().replace("+00:00", "Z"), "event": event,
                "stage": name, "attempt": stage.get("attempt", 0),
                "status": status or stage.get("status", state["status"]),
                "reported_initiator": state.get("reported_initiator", {"requested_by": "legacy_unknown", "authenticated": False}),
                "metadata": metadata or {}}
        try:
            path = self._dir(state["id"]) / "journal.jsonl"
            if not new_run:
                checked = verify_anchor(inspect_journal(path, state["id"]), state.get("journal_head"))
                if not checked["verified"]:
                    raise JournalError(checked["validation_reason"])
            entry = append_event(path, state["id"], body, new_run=new_run)
            state["journal_head"] = {"seq": entry["seq"], "event_hash": entry["event_hash"]}
            return entry
        except (OSError, ValueError, TypeError) as exc:
            raise self._audit_failure(state, name, exc) from exc

    def journal(self, run_id):
        with self.lock:
            state = self._state(run_id)
            checked = verify_anchor(inspect_journal(self._dir(run_id) / "journal.jsonl", run_id), state.get("journal_head"))
            if state.get("audit_error"):
                checked.update(verified=False, validation_reason=state["audit_error"])
            checked["validation_reason"] = self._redact(checked["validation_reason"], run_id)
            return checked

    def _recover(self):
        for path in sorted(self.root.glob("*/run.json")):
            state = read_json(path)
            changed = False
            recovered = []
            for name, stage in state["stages"].items():
                if stage["status"] in ACTIVE:
                    pid = stage.get("pid")
                    if pid:
                        # Check ownership before killing an orphan group (PID reuse must not
                        # affect an unrelated process). Every command includes this run path.
                        probe = subprocess.run(["ps", "-p", str(pid), "-o", "command="], capture_output=True, text=True)
                        if str(path.parent) in probe.stdout:
                            try:
                                os.killpg(pid, signal.SIGKILL)
                            except ProcessLookupError:
                                pass
                    stage.update(status="interrupted", reason="Bridge restarted before stage completion; retry creates a fresh immutable attempt.", finished_at=now())
                    stage.pop("pid", None)
                    changed = True
                    recovered.append(name)
            if changed:
                state["status"] = "interrupted"
                try:
                    for name in recovered:
                        stage = state["stages"][name]
                        self._event(state, "restart_recovery", name, metadata={"reason": stage["reason"]})
                        self._event(state, "stage_interrupted", name, metadata={"reason": stage["reason"]})
                except LabStorageError:
                    # Missing legacy/corrupt journals remain unverified. Recovery
                    # still terminates owned orphans; it never invents old events.
                    pass
                self._save(state)

    def _redact(self, text: str, run_id: str | None = None) -> str:
        if self.data_config:
            text = text.replace(self.data_config, "<local-data-config>")
            source_parent = str(Path(self.data_config).parent)
            if source_parent != "/" and not Path(source_parent).is_relative_to(ROOT):
                text = text.replace(source_parent, "<local-data-root>")
        if run_id:
            text = text.replace(str(self.root / run_id) + "/", "")
        return text.replace(str(self.root), "<lab-runs>").replace(str(ROOT), "<repo>")

    def readiness(self):
        result = real_readiness(self.data_config)
        result["reason"] = self._redact(result["reason"])
        return result

    def status(self):
        with self.lock:
            return {"service": "motionscope-local-lab", "status": "ready", "stages": list(STAGES),
                    "max_parallel_stages": 1, "active": {"run_id": self.active[0], "stage": self.active[1]} if self.active else None,
                    "real": self.readiness(), "diagnostic": {"ready": True, "purpose": "test_fixture", "quality_claim": "Execution diagnostics only; real action quality is not measured."},
                    "production_ready": False, "latest_runs": self.list_runs(limit=10)}

    def create(self, profile, context=None):
        with self.lock:
            run_id = uuid.uuid4().hex
            directory = self.root / run_id
            directory.mkdir(exist_ok=False)
            private = {"profile": profile, "data_config": self.data_config}
            if self.data_config and Path(self.data_config).is_file():
                private["source_config_sha256"] = sha256(Path(self.data_config))
            write_json(directory / "private.json", private)
            state = {"id": run_id, "profile": profile,
                     "purpose": "test_fixture" if profile == "diagnostic" else "training_candidate",
                     "status": "pending", "created_at": now(), "production_ready": False, "journal_head": {"seq": 0, "event_hash": None},
                     "stages": {name: {"name": name, "run_id": run_id, "status": "pending", "attempt": 0,
                                       "reason": None, "outputs": [], "result": None} for name in STAGES},
                     "links": {"self": f"/api/lab/runs/{run_id}"}}
            state["reported_initiator"] = {"requested_by": "local_operator", **(context or {}), "authenticated": False}
            write_json(directory / "run.json", state)
            self._event(state, "run_created", metadata={"profile": profile, "purpose": state["purpose"],
                        "runtime": runtime_versions(), "identity_notice": "Initiator labels are self-reported context, not authenticated identity."}, new_run=True)
            self._save(state)
            return self.run(run_id)

    def list_runs(self, limit=100):
        with self.lock:
            states = [read_json(p) for p in self.root.glob("*/run.json")]
            return [{k: s[k] for k in ("id", "profile", "purpose", "status", "created_at", "production_ready")}
                    for s in sorted(states, key=lambda s: s["created_at"], reverse=True)[:limit]]

    def run(self, run_id):
        with self.lock:
            state = self._state(run_id)
            state["stages"] = {name: self._public_stage(state, name) for name in STAGES}
            return state

    def stage(self, run_id, name):
        with self.lock:
            if name not in STAGES:
                raise KeyError(name)
            return self._public_stage(self._state(run_id), name)

    def _public_stage(self, state, name):
        stage = copy.deepcopy(state["stages"][name])
        stage.pop("pid", None)
        stage["logs"] = []
        if stage.get("attempt_dir"):
            log = self.root / state["id"] / stage["attempt_dir"] / "stdout.log"
            if log.exists():
                with log.open(encoding="utf-8", errors="replace") as handle:
                    stage["logs"] = [self._redact(line.rstrip(), state["id"]) for line in deque(handle, maxlen=100)]
        return stage

    def start(self, run_id, name):
        with self.lock:
            if name not in STAGES:
                raise KeyError(name)
            state = self._state(run_id)
            stage = state["stages"][name]
            if stage["status"] in ACTIVE or stage["status"] == "completed":
                return self._public_stage(state, name)
            missing = [n for n in DEPENDENCIES[name] if state["stages"][n]["status"] != "completed"]
            if missing:
                stage.update(status="blocked", reason="Complete prerequisite stages first: " + ", ".join(missing))
                state["status"] = "blocked"
                self._event(state, "stage_blocked", name, metadata={"reason": stage["reason"], "missing_dependencies": missing})
                self._save(state)
                raise LabConflict(self._public_stage(state, name))
            if self.active or self.stopping:
                blocked = self._public_stage(state, name)
                blocked.update(status="blocked", reason="The lab executes one stage at a time; wait for the active stage and retry.")
                self._event(state, "stage_blocked", name, status="blocked", metadata={"reason": blocked["reason"], "active": list(self.active) if self.active else None})
                self._save(state)
                raise LabConflict(blocked)
            previous = {"attempt": stage["attempt"], "status": stage["status"]}
            stage["attempt"] += 1
            attempt = self._dir(run_id) / "stages" / name / f"attempt-{stage['attempt']:04d}"
            attempt.mkdir(parents=True, exist_ok=False)
            stage.update(status="queued", reason=None, attempt_dir=str(attempt.relative_to(self._dir(run_id))),
                         queued_at=now(), started_at=None, finished_at=None, exit_code=None, outputs=[], result=None)
            state["status"] = "running"
            if previous["attempt"]:
                self._event(state, "retry", name, metadata={"previous_attempt": previous["attempt"], "previous_status": previous["status"], "fresh_attempt_dir": stage["attempt_dir"]})
            self._event(state, "stage_queued", name, metadata={"attempt_dir": stage["attempt_dir"]})
            self._save(state)
            self.cancel_requests.discard(run_id)
            self.active = (run_id, name)
            self.executor.submit(self._execute, run_id, name)
            return self._public_stage(state, name)

    def _command(self, state, name, attempt):
        directory = self._dir(state["id"])
        if name != "validate_dataset":
            validated = state["stages"]["validate_dataset"]
            original = directory / validated["attempt_dir"]
            if input_fingerprint(original) != validated["result"]["input_fingerprint"] or sha256(original / "data.base.json") != validated["result"]["data_config_sha256"]:
                raise ValueError("Frozen dataset bytes changed after validation; create a new run to establish a new input identity.")
        if name in {"validate_dataset", "inspect_results"}:
            return [sys.executable, "-u", "-m", "src.orchestration.worker", "--stage", name,
                    "--run-dir", str(directory), "--attempt-dir", str(attempt)]
        base = read_json(directory / state["stages"]["validate_dataset"]["result"]["data_config"])
        if name == "build_cache":
            cfg = {**base, "cache_dir": str(attempt / "cache")}
            config = attempt / "data.json"
            module = "src.data.aa_build"
        else:
            data_config = directory / state["stages"]["build_cache"]["attempt_dir"] / "data.json"
            if name == "benchmark":
                cfg = {"data_config": str(data_config), "output_dir": str(attempt / "output"),
                       "models": ["distance_velocity", "logistic_regression"], "grouping_window_s": 1.0,
                       "system_latency_s": 0.0, "max_distance_grid": [0.03, 0.05, 0.1, 0.2], "threshold_quantiles": 21}
                module = "src.evaluation.aa_benchmark"
            else:
                diagnostic = state["profile"] == "diagnostic"
                cfg = {"data_config": str(data_config), "output_dir": str(attempt / "output"),
                       "model_version": "lab-" + state["id"][:12], "seed": 13,
                       "primary_horizon_s": base["primary_horizon_s"],
                       "hidden_size_grid": [8] if diagnostic else [64, 32], "num_layers_grid": [1],
                       "dropout": 0.0, "epochs": 3 if diagnostic else 40, "patience": 3 if diagnostic else 6,
                       "batch_size": 32 if diagnostic else 64, "learning_rate": 0.001, "weight_decay": 0.0001,
                       "grouping_window_s": 1.0, "false_alert_budget_per_hour": 2.0,
                       "baselines": ["distance_velocity", "logistic_regression"], "max_distance_grid": [0.05, 0.1],
                       "detector_model": "yolo11n.pt", "tracker": "bytetrack", "detection_confidence": 0.35}
                module = "src.training.aa_gru"
            config = attempt / "config.json"
        write_json(config, cfg)
        command = [sys.executable, "-u", "-m", module, "--config", str(config)]
        if name == "benchmark":
            command += ["--report", "val"]
        return command

    def _outputs(self, directory, attempt):
        return [{"path": str(p.relative_to(directory)), "size_bytes": p.stat().st_size, "sha256": sha256(p)}
                for p in sorted(attempt.rglob("*")) if p.is_file() and p.name != "stdout.log"]

    def _result_summary(self, attempt, outcome):
        if not outcome:
            paths = list((attempt / "output").glob("*/results.json"))
            outcome = read_json(paths[0]) if len(paths) == 1 else {}
        summary = {key: outcome[key] for key in ("profile", "purpose", "artifact_purpose", "input_fingerprint", "reported_split", "weights_sha256", "train_windows", "val_windows", "production_ready", "selected_architecture") if key in outcome}
        if outcome.get("artifact") and isinstance(outcome["artifact"], dict):
            summary["artifact"] = {key: outcome["artifact"][key] for key in ("model_version", "weights_sha256") if key in outcome["artifact"]}
        return summary

    def _execute(self, run_id, name):
        process = None
        log = None
        try:
            with self.lock:
                state = self._state(run_id)
                stage = state["stages"][name]
                if stage["status"] != "queued" or run_id in self.cancel_requests:
                    return
                attempt = self._dir(run_id) / stage["attempt_dir"]
                command = self._command(state, name, attempt)
                public_command = ["python" if i == 0 else self._redact(v, run_id) for i, v in enumerate(command)]
                stage.update(status="running", started_at=now(), command=public_command)
                identity = state["stages"]["validate_dataset"].get("result") or {}
                self._event(state, "stage_started", name, metadata={"command": public_command, "input_fingerprint": identity.get("input_fingerprint")})
                self._save(state)
                # Deliberately pass a minimal environment. Do not expose local server
                # credentials to model subprocesses or print arbitrary environment values.
                environment = {key: os.environ[key] for key in ("PATH", "HOME", "TMPDIR", "LANG", "LC_ALL", "SYSTEMROOT") if key in os.environ}
                environment.update(PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8", OMP_NUM_THREADS="1", MKL_NUM_THREADS="1")
                log = (attempt / "stdout.log").open("w", encoding="utf-8")
                log.write("COMMAND: " + " ".join(public_command) + "\n")
                log.flush()
                process = subprocess.Popen(command, cwd=ROOT, env=environment, stdout=log, stderr=subprocess.STDOUT,
                                           text=True, start_new_session=True)
                self.process = process
                stage["pid"] = process.pid
                self._save(state)
            timed_out = False
            try:
                code = process.wait(timeout=self.timeout_s)
            except subprocess.TimeoutExpired:
                timed_out = True
                os.killpg(process.pid, signal.SIGKILL)
                code = process.wait()
            finally:
                log.close()
            with self.lock:
                state = self._state(run_id)
                stage = state["stages"][name]
                outcome_path = attempt / "stage-result.json"
                outcome = read_json(outcome_path) if outcome_path.is_file() else None
                if stage["status"] in {"cancelled", "interrupted"}:
                    pass
                elif timed_out:
                    stage.update(status="failed", reason=f"Stage exceeded its {self.timeout_s}s timeout; retry creates a fresh attempt.")
                elif code == 78 and outcome and outcome.get("blocked"):
                    stage.update(status="blocked", reason=self._redact(outcome["reason"], run_id))
                elif code != 0:
                    stage.update(status="failed", reason=f"Stage subprocess exited with code {code}; inspect its log tail.")
                else:
                    stage.update(status="completed", reason=None, result=outcome)
                stage.update(finished_at=now(), exit_code=code, outputs=self._outputs(self._dir(run_id), attempt))
                stage.pop("pid", None)
                log_meta = {"path": str((attempt / "stdout.log").relative_to(self._dir(run_id))),
                            "sha256": sha256(attempt / "stdout.log"), "size_bytes": (attempt / "stdout.log").stat().st_size}
                if stage["status"] == "completed":
                    state["status"] = ("diagnostic_complete" if state["profile"] == "diagnostic" else "awaiting_review") if name == STAGES[-1] else "ready_for_next_stage"
                else:
                    state["status"] = stage["status"]
                if stage["status"] not in {"cancelled", "interrupted"}:
                    self._event(state, "stage_" + stage["status"], name,
                                metadata={"exit_code": code, "reason": stage["reason"], "outputs": stage["outputs"], "log": log_meta, "result_summary": self._result_summary(attempt, outcome)})
                else:
                    self._event(state, "process_terminated", name,
                                metadata={"exit_code": code, "outputs": stage["outputs"], "log": log_meta, "reason": stage["reason"]})
                self._save(state)
        except LabStorageError:
            # _event persisted a visible audit error and blocked the stage. Do not
            # reinterpret an unrecorded transition as a successfully audited one.
            pass
        except Exception as exc:
            with self.lock:
                try:
                    state = self._state(run_id)
                    stage = state["stages"][name]
                    stage.update(status="failed", finished_at=now(), reason=self._redact(f"Stage runner error: {exc}", run_id))
                    stage.pop("pid", None)
                    state["status"] = "failed"
                    if isinstance(exc, OSError):
                        self._audit_failure(state, name, exc)
                    else:
                        self._event(state, "stage_failed", name, metadata={"reason": stage["reason"]})
                        self._save(state)
                except LabStorageError:
                    pass
                except OSError as storage_exc:
                    reason = self._redact(f"Stage state/audit storage is unavailable: {storage_exc}. The owned process is being stopped; review storage and create a new run.", run_id)
                    self.audit_failures[run_id] = (name, reason)
        finally:
            # A child remains owned until it has been terminated and reaped, even
            # when PID persistence, audit writes or error reporting themselves fail.
            cleaned = False
            try:
                self._terminate_process(process)
                cleaned = True
            finally:
                if log is not None:
                    try:
                        log.close()
                    except OSError as exc:
                        self.audit_failures[run_id] = (name, self._redact(f"Stage log storage failed during cleanup: {exc}. The owned process was stopped; review storage before continuing.", run_id))
                with self.lock:
                    if cleaned:
                        self.active = None
                        self.process = None
                    else:
                        self.stopping = True
                        self.audit_failures[run_id] = (name, "Owned process cleanup failed; the worker remains reserved. Stop the process and repair the local lab before continuing.")

    @staticmethod
    def _terminate_process(process):
        if process is None:
            return
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        finally:
            if process.poll() is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
            process.wait(timeout=5)

    def cancel(self, run_id, *, interrupted=False):
        with self.lock:
            owned = self.active and self.active[0] == run_id
            name = self.active[1] if owned else None
            if owned:
                # Stop first: storage errors must never prevent cancellation or
                # shutdown, nor allow a queued command to start afterwards.
                self.cancel_requests.add(run_id)
                self._terminate_process(self.process)
            try:
                state = self._state(run_id)
            except OSError as exc:
                reason = self._redact(f"Cancellation stopped owned work, but run state could not be read: {exc}. Cancellation was not persisted; review storage before continuing.", run_id)
                self.audit_failures[run_id] = (name, reason)
                raise LabStorageError(run_id, name, reason) from exc
            if not any(stage["status"] in ACTIVE for stage in state["stages"].values()):
                return self.run(run_id)
            audit_error = None
            for stage in state["stages"].values():
                if stage["status"] in ACTIVE:
                    stage.update(status="interrupted" if interrupted else "cancelled", finished_at=now(),
                                 reason="Bridge shut down before completion." if interrupted else "Cancelled by local operator.")
                    try:
                        self._event(state, "stage_" + stage["status"], stage["name"], metadata={"reason": stage["reason"]})
                    except LabStorageError as exc:
                        audit_error = exc
            state["status"] = "blocked" if state.get("audit_error") else "interrupted" if interrupted else "cancelled"
            try:
                self._save(state)
            except OSError as exc:
                audit_error = self._audit_failure(state, name, exc)
            if audit_error:
                raise audit_error
            return self.run(run_id)

    def close(self):
        try:
            with self.lock:
                self.stopping = True
                if self.active:
                    try:
                        self.cancel(self.active[0], interrupted=True)
                    except LabStorageError:
                        pass
        finally:
            self.executor.shutdown(wait=True)
