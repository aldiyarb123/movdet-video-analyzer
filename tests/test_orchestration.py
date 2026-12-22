"""The local lab executes actual ML modules while keeping fixtures diagnostic."""
from concurrent.futures import ThreadPoolExecutor
import json
import hashlib
import os
import signal
import sys
import threading
import time

from fastapi.testclient import TestClient
import pytest

from src.orchestration.app import create_app
from src.orchestration.service import LabConflict, LabService, LabStorageError, STAGES
from src.orchestration.worker import DatasetBlocked, validate_manifest, write_json
from src.orchestration.diagnostic import write_fixture
from src.orchestration.journal import canonical


def wait_stage(client, run_id, name, timeout=45):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        stage = client.get(f"/api/lab/runs/{run_id}/stages/{name}").json()
        if stage["status"] not in {"queued", "running"}:
            return stage
        time.sleep(0.025)
    raise AssertionError(f"Stage did not finish: {stage}")


def test_actual_diagnostic_cache_benchmark_training_and_inspection(tmp_path):
    pytest.importorskip("torch")
    with TestClient(create_app(runs_dir=tmp_path / "runs")) as client:
        run = client.post("/api/lab/runs", json={"profile": "diagnostic"}).json()
        assert run["purpose"] == "test_fixture"
        for name in STAGES:
            start = client.post(f"/api/lab/runs/{run['id']}/stages/{name}")
            assert start.status_code == 202, start.text
            finished = wait_stage(client, run["id"], name)
            assert finished["status"] == "completed", finished
            assert finished["attempt"] == 1 and finished["exit_code"] == 0
            assert finished["command"][2:4] == ["-m", {
                "validate_dataset": "src.orchestration.worker", "build_cache": "src.data.aa_build",
                "benchmark": "src.evaluation.aa_benchmark", "train_gru": "src.training.aa_gru",
                "inspect_results": "src.orchestration.worker"}[name]]
            assert finished["logs"] and finished["outputs"]
        result = finished["result"]
        assert result["purpose"] == "test_fixture" and result["reported_split"] == "val"
        assert result["production_ready"] is False and result["deployed"] is False
        assert result["curves"] and result["train_windows"] > 0 and result["val_windows"] > 0
        assert set(result["baseline_validation_metrics"]["1"]) == {"distance_velocity", "logistic_regression"}
        assert len(result["input_fingerprint"]) == 64
        assert len(result["weights_sha256"]) == 64
        assert "real action quality is not measured" in result["quality_claim"]
        assert client.get(f"/api/lab/runs/{run['id']}").json()["status"] == "diagnostic_complete"
        # Completed stages are immutable/idempotent, including their output checksums.
        replay = client.post(f"/api/lab/runs/{run['id']}/stages/inspect_results").json()
        assert replay["attempt"] == 1 and replay["outputs"] == finished["outputs"]
        assert client.post(f"/api/lab/runs/{run['id']}/cancel").json()["status"] == "diagnostic_complete"
        journal = client.get(f"/api/lab/runs/{run['id']}/journal").json()
        assert journal["verified"] and not journal["legacy_unverified"]
        entries = journal["entries"]
        assert [event["event"] for event in entries] == ["run_created"] + [
            event for _ in STAGES for event in ("stage_queued", "stage_started", "stage_completed")]
        assert [entry["seq"] for entry in entries] == list(range(1, len(entries) + 1))
        assert entries[0]["previous_hash"] is None
        for previous, entry in zip(entries, entries[1:]):
            assert entry["previous_hash"] == previous["event_hash"]
            assert entry["event_hash"] == hashlib.sha256(canonical({k: v for k, v in entry.items() if k != "event_hash"})).hexdigest()
        assert entries[-1]["metadata"]["outputs"]
        assert entries[-1]["metadata"]["result_summary"]["weights_sha256"] == result["weights_sha256"]
        assert len(entries[-1]["metadata"]["log"]["sha256"]) == 64
    with TestClient(create_app(runs_dir=tmp_path / "runs")) as client:
        assert client.get(f"/api/lab/runs/{run['id']}").json()["status"] == "diagnostic_complete"
        assert client.get("/api/lab/runs").json()["runs"][0]["id"] == run["id"]
        assert client.get(f"/api/lab/runs/{run['id']}/journal").json()["verified"]


def test_missing_real_dataset_and_dependencies_are_actionable(tmp_path, monkeypatch):
    monkeypatch.delenv("MOVDET_LAB_DATA_CONFIG", raising=False)
    with TestClient(create_app(runs_dir=tmp_path)) as client:
        assert client.get("/api/lab/status").json()["real"]["ready"] is False
        run = client.post("/api/lab/runs", json={"profile": "real"}).json()
        blocked = client.post(f"/api/lab/runs/{run['id']}/stages/train_gru")
        assert blocked.status_code == 409 and "prerequisite" in blocked.json()["reason"]
        assert client.post(f"/api/lab/runs/{run['id']}/stages/validate_dataset").status_code == 202
        stage = wait_stage(client, run["id"], "validate_dataset")
        assert stage["status"] == "blocked" and "MOVDET_LAB_DATA_CONFIG" in stage["reason"]
        assert client.post("/api/lab/runs", json={"profile": "diagnostic", "command": "anything"}).status_code == 422
        assert client.post(f"/api/lab/runs/{run['id']}/stages/validate_dataset", json={"command": "anything"}).status_code == 422
        assert client.get("/api/lab/runs/../private.json").status_code == 404


def test_concurrent_duplicate_requests_start_one_attempt(tmp_path):
    service = LabService(tmp_path)
    try:
        run = service.create("diagnostic")
        with ThreadPoolExecutor(max_workers=8) as pool:
            responses = list(pool.map(lambda _: service.start(run["id"], "validate_dataset"), range(8)))
        assert {r["attempt"] for r in responses} == {1}
        assert len(list(tmp_path.glob("*/stages/validate_dataset/attempt-*"))) == 1
    finally:
        service.close()


def test_restart_marks_unfinished_attempt_interrupted_and_preserves_logs(tmp_path):
    service = LabService(tmp_path)
    run = service.create("diagnostic")
    service.close()
    path = tmp_path / run["id"] / "run.json"
    state = json.loads(path.read_text())
    attempt = tmp_path / run["id"] / "stages/validate_dataset/attempt-0001"
    attempt.mkdir(parents=True)
    (attempt / "stdout.log").write_text("partial run log\n")
    state["status"] = "running"
    state["stages"]["validate_dataset"].update(status="running", attempt=1, attempt_dir=str(attempt.relative_to(path.parent)))
    write_json(path, state)
    recovered = LabService(tmp_path)
    try:
        stage = recovered.stage(run["id"], "validate_dataset")
        assert stage["status"] == "interrupted" and stage["logs"] == ["partial run log"]
        journal = recovered.journal(run["id"])
        assert journal["verified"] and [e["event"] for e in journal["entries"]][-2:] == ["restart_recovery", "stage_interrupted"]
        retry = recovered.start(run["id"], "validate_dataset")
        assert retry["attempt"] == 2 and (attempt / "stdout.log").read_text() == "partial run log\n"
        journal = recovered.journal(run["id"])
        events = journal["entries"]
        retried = next(entry for entry in events if entry["event"] == "retry")
        assert retried["attempt"] == 2 and retried["metadata"]["previous_attempt"] == 1
    finally:
        recovered.close()


def test_fixture_cannot_enter_real_profile_and_review_is_explicit(tmp_path):
    manifest = write_fixture(tmp_path / "input")
    assert validate_manifest(manifest, require_real=False)["session_split_validation"] == "passed"
    with pytest.raises(DatasetBlocked, match="Synthetic feature caches"):
        validate_manifest(manifest, require_real=True)
    label = next((manifest.parent / "labels").glob("*.json"))
    data = json.loads(label.read_text())
    data.pop("reviewed")
    write_json(label, data)
    with pytest.raises(DatasetBlocked, match="reviewed=true"):
        validate_manifest(manifest, require_real=False)


def test_dataset_summary_counts_actual_split_annotations_and_sessions(tmp_path):
    manifest = write_fixture(tmp_path / "input")
    summary = validate_manifest(manifest, require_real=False)
    assert summary["split_summary"] == {
        "train": {"recordings": 2, "session_count": 2, "annotations": 3,
                  "confirmed_positive_actions": {"pickup": 2, "handover": 1},
                  "no_event_annotations": 0, "cancelled_annotations": 0, "ambiguous_annotations": 0},
        "val": {"recordings": 1, "session_count": 1, "annotations": 2,
                "confirmed_positive_actions": {"pickup": 1, "handover": 1},
                "no_event_annotations": 0, "cancelled_annotations": 0, "ambiguous_annotations": 0},
        "continuous": {"recordings": 1, "session_count": 1, "annotations": 0,
                       "confirmed_positive_actions": {"pickup": 0, "handover": 0},
                       "no_event_annotations": 0, "cancelled_annotations": 0, "ambiguous_annotations": 0},
    }
    # A confirmed cancelled no-event annotation has two attributes. An ambiguous
    # positive remains outside the confirmed-positive count rather than inflating it.
    label = manifest.parent / "labels" / "FIXVAL_R01.json"
    data = json.loads(label.read_text())
    no_event = {**data["annotations"][0], "action": "no_event", "outcome": "cancelled",
                "contact_time": None, "completion_time": None}
    ambiguous = {**data["annotations"][0], "annotation_status": "ambiguous"}
    data["annotations"].extend([no_event, ambiguous])
    write_json(label, data)
    changed = validate_manifest(manifest, require_real=False)["split_summary"]["val"]
    assert changed["annotations"] == 4
    assert changed["confirmed_positive_actions"] == {"pickup": 1, "handover": 1}
    assert changed["no_event_annotations"] == changed["cancelled_annotations"] == changed["ambiguous_annotations"] == 1


def test_changed_snapshot_cannot_be_used_by_later_stages(tmp_path):
    with TestClient(create_app(runs_dir=tmp_path)) as client:
        run = client.post("/api/lab/runs", json={"profile": "diagnostic"}).json()
        client.post(f"/api/lab/runs/{run['id']}/stages/validate_dataset")
        stage = wait_stage(client, run["id"], "validate_dataset")
        assert stage["status"] == "completed"
        feature = next((tmp_path / run["id"] / stage["attempt_dir"] / "input" / "features").glob("*.jsonl"))
        with feature.open("a") as handle:
            handle.write("\n")
        client.post(f"/api/lab/runs/{run['id']}/stages/build_cache")
        rejected = wait_stage(client, run["id"], "build_cache")
        assert rejected["status"] == "failed" and "Frozen dataset bytes changed" in rejected["reason"]


def test_cancellation_terminates_stage_process_group(tmp_path, monkeypatch):
    monkeypatch.setattr(LabService, "_command", lambda *args: [sys.executable, "-u", "-c", "import time; print('stage waiting', flush=True); time.sleep(60)"])
    with TestClient(create_app(runs_dir=tmp_path)) as client:
        run = client.post("/api/lab/runs", json={"profile": "diagnostic"}).json()
        client.post(f"/api/lab/runs/{run['id']}/stages/validate_dataset")
        service = client.app.state.lab
        deadline = time.monotonic() + 5
        while service.process is None and time.monotonic() < deadline:
            time.sleep(0.01)
        process = service.process
        assert process is not None
        other = client.post("/api/lab/runs", json={"profile": "diagnostic"}).json()
        busy = client.post(f"/api/lab/runs/{other['id']}/stages/validate_dataset")
        assert busy.status_code == 409
        busy_journal = client.get(f"/api/lab/runs/{other['id']}/journal").json()
        assert busy_journal["verified"]
        assert busy_journal["entries"][-1]["event"] == "stage_blocked"
        assert busy_journal["entries"][-1]["status"] == "blocked"
        response = client.post(f"/api/lab/runs/{run['id']}/cancel").json()
        assert response["status"] == "cancelled"
        assert process.wait(timeout=5) == -signal.SIGKILL
        while service.active and time.monotonic() < deadline:
            time.sleep(0.01)
        stage = client.get(f"/api/lab/runs/{run['id']}/stages/validate_dataset").json()
        assert stage["status"] == "cancelled" and stage["exit_code"] == -signal.SIGKILL
        journal = client.get(f"/api/lab/runs/{run['id']}/journal").json()
        assert journal["verified"]
        assert [e["event"] for e in journal["entries"]][-2:] == ["stage_cancelled", "process_terminated"]
        with pytest.raises(ProcessLookupError):
            os.killpg(process.pid, 0)


def test_timeout_fails_attempt_and_retry_preserves_previous_log(tmp_path, monkeypatch):
    monkeypatch.setattr(LabService, "_command", lambda *args: [sys.executable, "-u", "-c", "import time; print('stage waiting', flush=True); time.sleep(60)"])
    with TestClient(create_app(runs_dir=tmp_path, timeout_s=1)) as client:
        run = client.post("/api/lab/runs", json={"profile": "diagnostic"}).json()
        client.post(f"/api/lab/runs/{run['id']}/stages/validate_dataset")
        stage = wait_stage(client, run["id"], "validate_dataset")
        assert stage["status"] == "failed" and "1s timeout" in stage["reason"]
        assert stage["exit_code"] == -signal.SIGKILL
        assert "stage waiting" in stage["logs"]
        original_log = tmp_path / run["id"] / stage["attempt_dir"] / "stdout.log"
        original = original_log.read_bytes()
        retry = client.post(f"/api/lab/runs/{run['id']}/stages/validate_dataset").json()
        assert retry["attempt"] == 2 and original_log.read_bytes() == original


def test_journal_context_is_self_reported_and_runtime_metadata_has_no_environment(tmp_path, monkeypatch):
    sentinel = "must-not-appear-in-audit-journal-secret"
    monkeypatch.setenv("MOVDET_TEST_CREDENTIAL", sentinel)
    with TestClient(create_app(runs_dir=tmp_path)) as client:
        body = {"profile": "diagnostic", "requested_by": "Local workflow label", "workflow_id": "lab-flow", "workflow_execution_id": "55"}
        run = client.post("/api/lab/runs", json=body).json()
        journal = client.get(f"/api/lab/runs/{run['id']}/journal").json()
        entry = journal["entries"][0]
        assert journal["verified"] and entry["reported_initiator"] == {
            "requested_by": "Local workflow label", "workflow_id": "lab-flow", "workflow_execution_id": "55", "authenticated": False}
        assert run["reported_initiator"] == entry["reported_initiator"]
        runtime = entry["metadata"]["runtime"]
        assert set(runtime) == {"git_commit", "git_dirty", "source_fingerprint", "python", "packages"}
        assert isinstance(runtime["git_dirty"], (bool, type(None)))
        assert len(runtime["source_fingerprint"]["sha256"]) == 64
        assert runtime["source_fingerprint"]["file_count"] > 10
        assert set(runtime["packages"]) == {"fastapi", "pydantic", "uvicorn", "numpy", "torch", "jsonschema"}
        assert runtime["python"]["version"] and sentinel not in json.dumps(journal)
        assert "not authenticated identity" in entry["metadata"]["identity_notice"]
        assert client.post("/api/lab/runs", json={"profile": "real", "requested_by": "x" * 81}).status_code == 422
        assert client.post("/api/lab/runs", json={"profile": "real", "workflow_id": "x" * 65}).status_code == 422


def test_tampered_or_legacy_journal_blocks_new_execution_without_reset(tmp_path):
    with TestClient(create_app(runs_dir=tmp_path)) as client:
        run = client.post("/api/lab/runs", json={"profile": "diagnostic"}).json()
        path = tmp_path / run["id"] / "journal.jsonl"
        tampered = json.loads(path.read_text())
        tampered["metadata"]["profile"] = "altered"
        path.write_text(json.dumps(tampered) + "\n")
        altered_bytes = path.read_bytes()
        journal = client.get(f"/api/lab/runs/{run['id']}/journal").json()
        assert not journal["verified"] and "event_hash mismatch" in journal["validation_reason"]
        response = client.post(f"/api/lab/runs/{run['id']}/stages/validate_dataset")
        assert response.status_code == 503 and response.json()["status"] == "blocked"
        assert "Audit journal is unavailable" in response.json()["reason"]
        assert path.read_bytes() == altered_bytes and client.app.state.lab.process is None
        legacy = client.post("/api/lab/runs", json={"profile": "diagnostic"}).json()
        legacy_path = tmp_path / legacy["id"] / "journal.jsonl"
        legacy_path.unlink()
        missing = client.get(f"/api/lab/runs/{legacy['id']}/journal").json()
        assert not missing["verified"] and missing["legacy_unverified"]
        assert client.post(f"/api/lab/runs/{legacy['id']}/stages/validate_dataset").status_code == 503
        assert not legacy_path.exists()


def test_journal_write_failure_is_visible_and_does_not_launch_process(tmp_path, monkeypatch):
    with TestClient(create_app(runs_dir=tmp_path)) as client:
        run = client.post("/api/lab/runs", json={"profile": "diagnostic"}).json()
        path = tmp_path / run["id"] / "journal.jsonl"
        original = path.read_bytes()
        def unavailable(*args, **kwargs):
            raise OSError("audit volume is read-only")
        monkeypatch.setattr("src.orchestration.service.append_event", unavailable)
        response = client.post(f"/api/lab/runs/{run['id']}/stages/validate_dataset")
        assert response.status_code == 503 and "Restore writable, intact audit storage" in response.json()["reason"]
        assert client.app.state.lab.process is None and path.read_bytes() == original
        stage = client.get(f"/api/lab/runs/{run['id']}/stages/validate_dataset").json()
        assert stage["status"] == "blocked" and stage.get("started_at") is None
        assert not client.get(f"/api/lab/runs/{run['id']}/journal").json()["verified"]


def test_complete_tail_line_deletion_or_uncommitted_append_breaks_persisted_head(tmp_path):
    with TestClient(create_app(runs_dir=tmp_path)) as client:
        run = client.post("/api/lab/runs", json={"profile": "diagnostic"}).json()
        # This records a genuine dependency failure as a second complete line.
        assert client.post(f"/api/lab/runs/{run['id']}/stages/train_gru").status_code == 409
        path = tmp_path / run["id"] / "journal.jsonl"
        lines = path.read_bytes().splitlines(keepends=True)
        assert len(lines) == 2
        path.write_bytes(b"".join(lines[:-1]))
        result = client.get(f"/api/lab/runs/{run['id']}/journal").json()
        assert not result["verified"] and "head differs" in result["validation_reason"]
        assert client.post(f"/api/lab/runs/{run['id']}/stages/validate_dataset").status_code == 503
        assert client.app.state.lab.process is None and path.read_bytes() == lines[0]
        # Also represent a crash after a valid append but before the state anchor
        # commits. A complete, correctly linked suffix still must not be accepted.
        other = client.post("/api/lab/runs", json={"profile": "diagnostic"}).json()
        service = client.app.state.lab
        with service.lock:
            state = service._state(other["id"])
            service._event(state, "stage_blocked", "train_gru", metadata={"reason": "uncommitted transition"})
        result = client.get(f"/api/lab/runs/{other['id']}/journal").json()
        assert not result["verified"] and "head differs" in result["validation_reason"]
        assert client.post(f"/api/lab/runs/{other['id']}/stages/validate_dataset").status_code == 503


def test_source_fingerprint_is_deterministic_and_tracks_local_source_changes(tmp_path, monkeypatch):
    from src.orchestration import journal
    (tmp_path / "src").mkdir()
    (tmp_path / "n8n" / "workflows").mkdir(parents=True)
    source = tmp_path / "src" / "example.py"
    source.write_text("value = 1\n")
    (tmp_path / "n8n" / "manage.py").write_text("value = 2\n")
    (tmp_path / "n8n" / "workflows" / "example.json").write_text('{"name":"fixture"}\n')
    monkeypatch.setattr(journal, "ROOT", tmp_path)
    before = journal.runtime_versions()["source_fingerprint"]
    assert before == journal.runtime_versions()["source_fingerprint"] and before["file_count"] == 3
    source.write_text("value = 3\n")
    after = journal.runtime_versions()["source_fingerprint"]
    assert after["sha256"] != before["sha256"] and after["file_count"] == 3


def test_failed_started_event_never_launches_subprocess(tmp_path, monkeypatch):
    from src.orchestration.service import append_event
    def unavailable_when_starting(path, run_id, body, **kwargs):
        if body["event"] == "stage_started":
            raise OSError("audit storage failed before process launch")
        return append_event(path, run_id, body, **kwargs)
    with TestClient(create_app(runs_dir=tmp_path)) as client:
        run = client.post("/api/lab/runs", json={"profile": "diagnostic"}).json()
        monkeypatch.setattr("src.orchestration.service.append_event", unavailable_when_starting)
        assert client.post(f"/api/lab/runs/{run['id']}/stages/validate_dataset").status_code == 202
        stage = wait_stage(client, run["id"], "validate_dataset")
        assert stage["status"] == "blocked" and "before process launch" in stage["reason"]
        assert client.app.state.lab.process is None
        journal = client.get(f"/api/lab/runs/{run['id']}/journal").json()
        assert not journal["verified"]
        assert [e["event"] for e in journal["entries"]] == ["run_created", "stage_queued"]


def test_pid_state_write_failure_reaps_process_before_releasing_worker(tmp_path, monkeypatch):
    monkeypatch.setattr(LabService, "_command", lambda *args: [sys.executable, "-u", "-c", "import time; time.sleep(60)"])
    service = LabService(tmp_path)
    cleanup_entered, allow_cleanup = threading.Event(), threading.Event()
    original_save, original_terminate = service._save, service._terminate_process
    def fail_pid_write(state):
        if any(stage.get("pid") for stage in state["stages"].values()):
            raise OSError("disk full while persisting PID")
        return original_save(state)
    def pause_before_reaping(process):
        if process is not None:
            cleanup_entered.set()
            assert allow_cleanup.wait(5)
        return original_terminate(process)
    try:
        run = service.create("diagnostic")
        other = service.create("diagnostic")
        monkeypatch.setattr(service, "_save", fail_pid_write)
        monkeypatch.setattr(service, "_terminate_process", pause_before_reaping)
        service.start(run["id"], "validate_dataset")
        assert cleanup_entered.wait(5)
        process = service.process
        assert process is not None and process.poll() is None
        assert service.active == (run["id"], "validate_dataset")
        with pytest.raises(LabConflict):
            service.start(other["id"], "validate_dataset")
        assert service.process is process and service.active is not None
        allow_cleanup.set()
        deadline = time.monotonic() + 5
        while service.active and time.monotonic() < deadline:
            time.sleep(0.01)
        assert process.poll() == -signal.SIGKILL
        assert service.active is None and service.process is None
        stage = service.stage(run["id"], "validate_dataset")
        assert stage["status"] == "blocked" and "persisting PID" in stage["reason"]
        assert not service.journal(run["id"])["verified"]
    finally:
        allow_cleanup.set()
        service.close()


@pytest.mark.parametrize("operation", ["cancel", "close"])
def test_cancel_and_shutdown_reap_process_even_when_all_storage_writes_fail(tmp_path, monkeypatch, operation):
    monkeypatch.setattr(LabService, "_command", lambda *args: [sys.executable, "-u", "-c", "import time; time.sleep(60)"])
    service = LabService(tmp_path)
    try:
        run = service.create("diagnostic")
        service.start(run["id"], "validate_dataset")
        deadline = time.monotonic() + 5
        while service.process is None and time.monotonic() < deadline:
            time.sleep(0.01)
        process = service.process
        assert process is not None and process.poll() is None
        def unavailable(*args, **kwargs):
            raise OSError("audit/state volume is read-only")
        monkeypatch.setattr(service, "_save", unavailable)
        monkeypatch.setattr("src.orchestration.service.append_event", unavailable)
        if operation == "cancel":
            with pytest.raises(LabStorageError, match="read-only"):
                service.cancel(run["id"])
        else:
            service.close()
        assert process.poll() == -signal.SIGKILL
        service.close()
        assert service.process is None and service.active is None
        assert not service.journal(run["id"])["verified"]
        assert service.run(run["id"])["status"] == "blocked"
        with pytest.raises(ProcessLookupError):
            os.killpg(process.pid, 0)
    finally:
        service.close()
