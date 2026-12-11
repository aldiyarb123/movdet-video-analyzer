"""Safety and control-flow contracts for the importable n8n workflows."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import re
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("motionscope_workflows", ROOT / "n8n" / "generate_workflows.py")
generator = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(generator)


def _nodes(workflow):
    return {node["name"]: node for node in workflow["nodes"]}


def _targets(workflow, source, output=0):
    outputs = workflow["connections"].get(source, {}).get("main", [])
    return [edge["node"] for edge in outputs[output]] if len(outputs) > output else []


def _reachable(workflow, start, excluded=()):
    visited, pending = set(), [start]
    while pending:
        current = pending.pop()
        if current in visited or current in excluded:
            continue
        visited.add(current)
        for branch in workflow["connections"].get(current, {}).get("main", []):
            pending.extend(edge["node"] for edge in branch)
    return visited


@pytest.mark.parametrize("workflow", generator.build_workflows(), ids=lambda w: w["id"])
def test_export_is_connected_and_every_expression_reference_exists(workflow):
    nodes = _nodes(workflow)
    assert len(nodes) == len(workflow["nodes"])
    assert len({node["id"] for node in nodes.values()}) == len(nodes)
    trigger = [name for name, node in nodes.items() if node["type"].endswith(".manualTrigger")]
    assert len(trigger) == 1
    executable = {name for name, node in nodes.items() if not node["type"].endswith(".stickyNote")}
    assert _reachable(workflow, trigger[0]) == executable
    for source, connections in workflow["connections"].items():
        assert source in nodes
        for branch in connections["main"]:
            assert all(edge["node"] in nodes and edge["index"] == 0 for edge in branch)
    for node in nodes.values():
        for reference in re.findall(r"\$\('([^']+)'\)", json.dumps(node["parameters"], ensure_ascii=False)):
            assert reference in nodes


@pytest.mark.parametrize("profile", ["diagnostic", "real"])
def test_training_stages_cannot_advance_without_completion(profile):
    workflow = generator.build_workflows()[0 if profile == "diagnostic" else 1]
    nodes = _nodes(workflow)
    previous = "Create training run"
    for index, (stage, label, _, _) in enumerate(generator.STAGES):
        start = f"{label} — start"
        accepted = f"{label} — start accepted?"
        clock = f"{label} — poll clock"
        wait = f"{label} — wait 1s"
        poll = f"{label} — status"
        completed = f"{label} — completed?"
        active = f"{label} — active within 15m?"
        stopped = f"{label} — stop with reason"
        next_start = (f"{generator.STAGES[index + 1][1]} — start"
                      if index + 1 < len(generator.STAGES) else "Read training run summary")
        assert _targets(workflow, previous) == [start]
        assert _targets(workflow, start) == [accepted]
        assert _targets(workflow, accepted, 0) == [clock]
        assert _targets(workflow, accepted, 1) == [stopped]
        # Rejected POST responses carry the original reason straight to Stop;
        # polling a persisted pending stage must never hide a busy/integrity block.
        assert poll not in _reachable(workflow, stopped)
        assert clock not in _reachable(workflow, start, excluded={accepted})
        assert "$json.reason" in nodes[stopped]["parameters"]["errorMessage"]
        assert _targets(workflow, clock) == [wait]
        assert _targets(workflow, wait) == [poll]
        assert _targets(workflow, poll) == [completed]
        assert _targets(workflow, completed, 0) == [next_start]
        assert _targets(workflow, completed, 1) == [active]
        assert _targets(workflow, active, 0) == [wait]
        assert _targets(workflow, active, 1) == [stopped]
        assert not _targets(workflow, stopped)
        # Removing this gate cuts all paths from run creation to the next stage.
        assert next_start not in _reachable(workflow, "Create training run", excluded={completed})
        assert nodes[start]["parameters"]["method"] == "POST"
        assert nodes[poll]["parameters"]["method"] == "GET"
        assert f"/stages/{stage}" in nodes[start]["parameters"]["url"]
        # Stage POST409 is a useful blocker response, not an opaque HTTP error.
        assert nodes[start]["parameters"]["options"]["response"]["response"]["neverError"] is True
        previous = completed


def test_real_and_diagnostic_profiles_have_separate_immutable_configuration():
    diagnostic, real, _ = generator.build_workflows()
    for profile, workflow in [("diagnostic", diagnostic), ("real", real)]:
        config = _nodes(workflow)["Training configuration"]["parameters"]["assignments"]["assignments"]
        assert {entry["name"]: entry["value"] for entry in config}["profile"] == profile
        assert workflow["active"] is False
        assert "profile: $('Training configuration').first().json.profile" in _nodes(workflow)["Create training run"]["parameters"]["jsonBody"]
    assert diagnostic["id"] != real["id"]
    real_executable = [node for node in real["nodes"] if not node["type"].endswith(".stickyNote")]
    assert "diagnostic" not in json.dumps(real_executable)
    assert not any("deploy" in node["name"].lower() or "final test" in node["name"].lower() for node in real_executable)


def test_generated_templates_match_generator_and_contain_no_machine_paths():
    for scope, workflow in zip(generator.WORKFLOW_FILES, generator.build_workflows()):
        path = ROOT / "n8n" / "workflows" / generator.WORKFLOW_FILES[scope]
        assert json.loads(path.read_text()) == workflow
        assert "/Users/" not in path.read_text()
    application = generator.build_workflows()[-1]
    config = _nodes(application)["Application configuration"]["parameters"]["assignments"]["assignments"]
    assert next(field["value"] for field in config if field["name"] == "video_path") == generator.VIDEO_PATH_PLACEHOLDER


@pytest.mark.parametrize("workflow", generator.build_workflows(), ids=lambda w: w["id"])
def test_only_credential_free_builtin_nodes_and_saved_execution_data(workflow):
    allowed = {"manualTrigger", "set", "httpRequest", "wait", "if", "stopAndError", "stickyNote", "readWriteFile"}
    for node in workflow["nodes"]:
        assert node["type"].startswith("n8n-nodes-base.")
        assert node["type"].split(".")[-1] in allowed
        assert not node.get("credentials")
        assert not node.get("continueOnFail")
        if node["type"].endswith(".httpRequest"):
            assert node["parameters"]["authentication"] == "none"
            assert node["parameters"]["options"]["timeout"] == 30000
        if node["type"].endswith(".wait"):
            assert node["parameters"] == {"resume": "timeInterval", "amount": 1, "unit": "seconds"}
    settings = workflow["settings"]
    assert settings["saveDataSuccessExecution"] == settings["saveDataErrorExecution"] == "all"
    assert settings["saveManualExecutions"] is True
    assert settings["saveExecutionProgress"] is True
    assert 0 < settings["executionTimeout"] <= 4800
    assert "https://" not in json.dumps(workflow)


def test_application_uploads_file_bytes_and_reads_scoped_real_results():
    workflow = generator.build_workflows()[-1]
    nodes = _nodes(workflow)
    assert nodes["Read actual local video"]["type"] == "n8n-nodes-base.readWriteFile"
    upload = nodes["Upload video and create analysis job"]["parameters"]
    assert upload["contentType"] == "multipart-form-data"
    body = upload["bodyParameters"]["parameters"]
    assert body[0] == {"parameterType": "formBinaryData", "name": "video", "inputDataFieldName": "video"}
    settings = json.loads(body[1]["value"])
    assert settings["classes"] == ["person", "bus"]
    assert settings["backend"] == "yolo"
    assert settings["features"]["enabled"] is settings["anticipation"]["enabled"] is settings["alerts"]["enabled"] is False
    assert _targets(workflow, "Analysis done?", 0) == ["Read actual track results"]
    assert "/tracks" in nodes["Read actual track results"]["parameters"]["url"]
    assert _targets(workflow, "Read actual track results") == ["Read alerts for this file job"]
    filters = nodes["Read alerts for this file job"]["parameters"]["queryParameters"]["parameters"]
    assert {item["name"]: item["value"] for item in filters}["source_kind"] == "file"
    assert "first().json.id" in {item["name"]: item["value"] for item in filters}["run_id"]


def test_parameterization_keeps_ids_stable_and_rejects_remote_or_authenticated_services():
    defaults = generator.build_workflows()
    custom = generator.build_workflows(bridge_url="http://localhost:9998", api_url="http://127.0.0.1:9999", video_path="/allowed/clip.mp4")
    assert [flow["id"] for flow in defaults] == [flow["id"] for flow in custom]
    assert [[node["id"] for node in flow["nodes"]] for flow in defaults] == [[node["id"] for node in flow["nodes"]] for flow in custom]
    assert "http://localhost:9998" in json.dumps(custom[0])
    assert "/allowed/clip.mp4" in json.dumps(custom[-1])
    for value in ["https://api.example.com", "http://user:password@localhost:8770", "http://127.0.0.1:8770/path", "http://127.0.0.1.evil.example"]:
        with pytest.raises(ValueError, match="loopback"):
            generator.build_workflows(bridge_url=value)


def test_actual_gate_expressions_reject_start_blockers_and_bound_polling():
    """Evaluate exported JS expressions, including timeout boundary, without n8n installed."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is needed to evaluate n8n's JavaScript expressions")
    cases = []
    for workflow in generator.build_workflows():
        for item in workflow["nodes"]:
            if not item["type"].endswith(".if"):
                continue
            expression = item["parameters"]["conditions"]["conditions"][0]["leftValue"]
            active = "within 15m?" in item["name"]
            accepted = item["name"].endswith("— start accepted?")
            success = "done" if workflow["id"] == generator.WORKFLOW_IDS["application"] else "completed"
            for status in ["pending", "queued", "running", "completed", "done", "blocked", "failed", "cancelled", "interrupted", "unknown", None]:
                for elapsed in [1000, generator.POLL_TIMEOUT_MS - 1, generator.POLL_TIMEOUT_MS, generator.POLL_TIMEOUT_MS + 1]:
                    if accepted:
                        expected = status in ["queued", "running", "completed"]
                    elif active:
                        expected = status in (["queued", "running"] if success == "done" else ["pending", "queued", "running"]) and elapsed < generator.POLL_TIMEOUT_MS
                    else:
                        expected = status == success
                    cases.append({"expression": expression[3:-2].strip(), "status": status,
                                  "now": elapsed, "expected": expected})
    script = """
const fs = require('fs');
const vm = require('vm');
for (const c of JSON.parse(fs.readFileSync(0, 'utf8'))) {
  const context = {$json: {status: c.status}, Date: {now: () => c.now},
    $: () => ({first: () => ({json: {started_at_ms: 0, poll_timeout_ms: 900000}})})};
  const actual = vm.runInNewContext(c.expression, context);
  if (actual !== c.expected) throw Error(JSON.stringify({...c, actual}));
}
"""
    result = subprocess.run([node, "-e", script], input=json.dumps(cases), text=True, capture_output=True, timeout=30)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("profile", ["diagnostic", "real"])
def test_training_journal_is_read_after_summary_and_failed_stages_expose_its_location(profile):
    workflow = generator.build_workflows()[0 if profile == "diagnostic" else 1]
    nodes = _nodes(workflow)
    assert _targets(workflow, "Read training run summary") == ["Read audit journal"]
    assert not _targets(workflow, "Read audit journal")
    journal = nodes["Read audit journal"]
    assert journal["parameters"]["method"] == "GET"
    assert journal["parameters"]["url"].endswith(" + '/journal' }}")
    assert "verified" in journal["notes"]
    for _, label, _, _ in generator.STAGES:
        stopped = nodes[f"{label} — stop with reason"]
        assert "$('Create training run').first().json.id" in stopped["parameters"]["errorMessage"]
        assert "'/journal'" in stopped["parameters"]["errorMessage"]
        assert not _targets(workflow, stopped["name"])


def test_run_context_expression_serializes_reported_workflow_and_execution_ids():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is needed to evaluate n8n's JavaScript expressions")
    cases = []
    for profile, workflow in zip(["diagnostic", "real"], generator.build_workflows()[:2]):
        expression = _nodes(workflow)["Create training run"]["parameters"]["jsonBody"]
        cases.append({"expression": expression[3:-2].strip(), "profile": profile, "workflow_id": workflow["id"]})
    script = """
const fs = require('fs');
const vm = require('vm');
for (const c of JSON.parse(fs.readFileSync(0, 'utf8'))) {
  const context = {$workflow: {id: c.workflow_id}, $execution: {id: 123},
    $: () => ({first: () => ({json: {profile: c.profile}})})};
  const actual = JSON.parse(JSON.stringify(vm.runInNewContext('(' + c.expression + ')', context)));
  const expected = {profile: c.profile, requested_by: 'n8n workflow',
    workflow_id: c.workflow_id, workflow_execution_id: '123'};
  if (JSON.stringify(actual) !== JSON.stringify(expected)) throw Error(JSON.stringify({actual, expected}));
}
"""
    result = subprocess.run([node, "-e", script], input=json.dumps(cases), text=True, capture_output=True, timeout=30)
    assert result.returncode == 0, result.stderr


def test_busy_and_integrity_blockers_keep_the_original_post_reason_without_polling():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is needed to evaluate n8n's JavaScript expressions")
    cases = []
    for workflow in generator.build_workflows()[:2]:
        nodes = _nodes(workflow)
        for _, label, _, _ in generator.STAGES:
            accepted = f"{label} — start accepted?"
            rejected = _targets(workflow, accepted, 1)
            assert rejected == [f"{label} — stop with reason"]
            assert nodes[rejected[0]]["type"] == "n8n-nodes-base.stopAndError"
            assert _reachable(workflow, rejected[0]) == set(rejected)
            for reason in ["Another training run is active", "Audit journal verification failed"]:
                cases.append({
                    "gate": nodes[accepted]["parameters"]["conditions"]["conditions"][0]["leftValue"][3:-2].strip(),
                    "error": nodes[rejected[0]]["parameters"]["errorMessage"][3:-2].strip(),
                    "reason": reason,
                })
    script = """
const fs = require('fs');
const vm = require('vm');
for (const c of JSON.parse(fs.readFileSync(0, 'utf8'))) {
  const context = {$json: {status: 'blocked', reason: c.reason},
    $: (name) => ({first: () => ({json: name === 'Create training run'
      ? {id: 'busy-run-123'} : {bridge_url: 'http://127.0.0.1:8770'}})})};
  if (vm.runInNewContext(c.gate, context) !== false) throw Error('Rejected POST entered polling');
  const message = vm.runInNewContext(c.error, context);
  if (!message.includes(c.reason) || !message.includes('busy-run-123') ||
      !message.includes('/api/lab/runs/busy-run-123/journal')) throw Error(message);
}
"""
    result = subprocess.run([node, "-e", script], input=json.dumps(cases), text=True, capture_output=True, timeout=30)
    assert result.returncode == 0, result.stderr
