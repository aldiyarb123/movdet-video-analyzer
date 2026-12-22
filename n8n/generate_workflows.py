#!/usr/bin/env python3
"""Build the reviewable, credential-free workflows for the local n8n runtime.

Node parameters are pinned to the built-in nodes shipped with n8n 2.50.9.
This module uses only the Python standard library and never runs training.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, uuid5


DEFAULT_BRIDGE_URL = "http://127.0.0.1:8770"
DEFAULT_API_URL = "http://127.0.0.1:8768"
VIDEO_PATH_PLACEHOLDER = "__LOCAL_VIDEO_PATH__"
POLL_TIMEOUT_MS = 15 * 60 * 1000
WORKFLOW_IDS = {
    "diagnostic": "MScLabDiagnostic",
    "real": "MScLabReal",
    "application": "MScApplication",
}
WORKFLOW_FILES = {
    "diagnostic": "01-diagnostic-training.json",
    "real": "02-real-training.json",
    "application": "03-application-analysis.json",
}
STAGES = (
    ("validate_dataset", "1 Validate dataset", "Dataset manifest and labels", "Dataset validation report; real inputs must exist"),
    ("build_cache", "2 Build feature cache", "Validated manifest and splits", "Feature cache and provenance, built by the project CLI"),
    ("benchmark", "3 Benchmark baselines", "Feature cache; train and validation splits", "Baseline metrics on validation data"),
    ("train_gru", "4 Train GRU", "Feature cache and training configuration", "Actual GRU checkpoint, training history and validation metrics"),
    ("inspect_results", "5 Inspect results", "Completed baseline and GRU artifacts", "Review summary and artifact paths; no deployment"),
)


def _local_url(value: str) -> str:
    parsed = urlsplit(value)
    if (parsed.scheme != "http" or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}
            or parsed.username or parsed.password or parsed.query or parsed.fragment
            or parsed.path not in {"", "/"}):
        raise ValueError("Workflow services must use a credential-free loopback HTTP base URL")
    # Accessing port also validates malformed port values.
    _ = parsed.port
    return value.rstrip("/")


def _uid(scope: str, name: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"motionscope/n8n/{scope}/{name}"))


def _node(scope: str, name: str, kind: str, parameters: dict, x: int, y: int,
          version: float = 1, **extra) -> dict:
    return {"id": _uid(scope, name), "name": name, "type": f"n8n-nodes-base.{kind}",
            "typeVersion": version, "position": [x, y], "parameters": parameters, **extra}


def _set(scope: str, name: str, values: dict, x: int, y: int) -> dict:
    assignments = []
    for key, value in values.items():
        field_type = "number" if isinstance(value, (int, float)) else "string"
        if key.endswith("_at_ms"):
            field_type = "number"
        assignments.append({"id": _uid(scope, f"{name}/{key}"), "name": key,
                            "value": value, "type": field_type})
    return _node(scope, name, "set", {"mode": "manual", "assignments": {"assignments": assignments},
                                     "includeOtherFields": False, "options": {}}, x, y, 3.4)


def _http(scope: str, name: str, method: str, url: str, x: int, y: int,
          *, never_error: bool = False, **parameters) -> dict:
    response = {"responseFormat": "json", "neverError": never_error}
    return _node(scope, name, "httpRequest", {
        "method": method, "url": url, "authentication": "none",
        "options": {"timeout": 30000, "response": {"response": response}}, **parameters,
    }, x, y, 4.2)


def _if(scope: str, name: str, expression: str, x: int, y: int) -> dict:
    return _node(scope, name, "if", {"conditions": {
        "options": {"caseSensitive": True, "leftValue": "", "typeValidation": "strict", "version": 2},
        "conditions": [{"id": _uid(scope, f"{name}/condition"), "leftValue": expression,
                        "rightValue": "", "operator": {"type": "boolean", "operation": "true", "singleValue": True}}],
        "combinator": "and"}, "options": {}}, x, y, 2.2)


def _wait(scope: str, name: str, x: int, y: int) -> dict:
    return _node(scope, name, "wait", {"resume": "timeInterval", "amount": 1, "unit": "seconds"},
                 x, y, 1.1, webhookId=_uid(scope, f"{name}/webhook"))


def _note(scope: str, name: str, content: str, x: int, y: int, width: int = 1240,
          height: int = 200, color: int = 5) -> dict:
    return _node(scope, name, "stickyNote", {"content": content, "width": width,
                                            "height": height, "color": color}, x, y)


def _connect(connections: dict, source: str, target: str, output: int = 0) -> None:
    branches = connections.setdefault(source, {"main": []})["main"]
    while len(branches) <= output:
        branches.append([])
    branches[output].append({"node": target, "type": "main", "index": 0})


def _workflow(scope: str, name: str, nodes: list, connections: dict) -> dict:
    return {"id": WORKFLOW_IDS[scope], "name": name, "active": False, "nodes": nodes,
            "connections": connections, "settings": {
                "executionOrder": "v1", "saveDataErrorExecution": "all",
                "saveDataSuccessExecution": "all", "saveManualExecutions": True,
                "saveExecutionProgress": True,
                "executionTimeout": 4800,
            }, "pinData": {}, "tags": [], "versionId": _uid(scope, "version-1")}


def _training(profile: str, bridge_url: str) -> dict:
    diagnostic = profile == "diagnostic"
    title = "MotionScope — Diagnostic training (synthetic test fixtures)" if diagnostic else "MotionScope — Real training (requires real dataset)"
    config_name, create_name = "Training configuration", "Create training run"
    nodes = [
        _node(profile, "Run training manually", "manualTrigger", {}, 0, 300),
        _set(profile, config_name, {"bridge_url": bridge_url, "profile": profile,
                                  "poll_timeout_ms": POLL_TIMEOUT_MS}, 220, 300),
        _http(profile, create_name, "POST", "={{ $('Training configuration').first().json.bridge_url + '/api/lab/runs' }}",
              440, 300, sendBody=True, contentType="json", specifyBody="json",
              jsonBody="={{ { profile: $('Training configuration').first().json.profile, requested_by: 'n8n workflow', workflow_id: String($workflow.id), workflow_execution_id: String($execution.id) } }}"),
    ]
    scope_text = (
        "## DIAGNOSTIC — synthetic fixtures, actual trainer\n"
        "Owner: local training bridge. This profile creates tiny deterministic synthetic inputs marked `purpose=test_fixture`. "
        "It runs the project validation, cache, baseline and GRU commands. Its metrics validate wiring and training behavior only; "
        "they are not evidence of real-world model quality.\n\n"
        if diagnostic else
        "## REAL TRAINING — real dataset required\n"
        "Owner: local training bridge. Configure the real dataset manifest in the bridge's real profile. "
        "Missing or invalid real inputs block validation; this workflow never substitutes synthetic fixtures. "
        "Training metrics use validation data only. Final-test evaluation and deployment require a separate review.\n\n"
    )
    nodes.append(_note(profile, "Training scope and review", scope_text +
                       "Manual execution only. Every stage is visible. HTTP calls stay on loopback; no provider tokens or credentials. "
                       "Stage logs, commands and outputs appear in each HTTP result and remain in saved n8n executions. "
                       "Polls wait one second and stop on a terminal status or after 15 minutes per stage. "
                       "Run creation reports the workflow and execution IDs to the bridge journal; this context is not authenticated identity. "
                       "The final journal node reads local integrity verification and recorded events.",
                       -20, -80, 700, 320, 4 if diagnostic else 3))
    connections = {}
    _connect(connections, "Run training manually", config_name)
    _connect(connections, config_name, create_name)
    previous = create_name
    for index, (stage, label, inputs, outputs) in enumerate(STAGES):
        x = 720 + index * 1380
        start, clock, wait, poll = f"{label} — start", f"{label} — poll clock", f"{label} — wait 1s", f"{label} — status"
        accepted = f"{label} — start accepted?"
        completed, active, stopped = f"{label} — completed?", f"{label} — active within 15m?", f"{label} — stop with reason"
        route = "={{ $('Training configuration').first().json.bridge_url + '/api/lab/runs/' + $('Create training run').first().json.id + '/stages/" + stage + "' }}"
        nodes += [
            _note(profile, f"{label} — contract", f"## {label}\n**Owner:** local training bridge\n\n**Input:** {inputs}\n\n**Output:** {outputs}", x - 20, 10),
            _http(profile, start, "POST", route, x, 300, never_error=True),
            _if(profile, accepted, "={{ ['queued', 'running', 'completed'].includes($json.status) }}", x + 110, 540),
            _set(profile, clock, {"started_at_ms": "={{ Date.now() }}"}, x + 220, 300),
            _wait(profile, wait, x + 440, 300),
            _http(profile, poll, "GET", route, x + 660, 300, never_error=True),
            _if(profile, completed, "={{ $json.status === 'completed' }}", x + 880, 300),
            _if(profile, active,
                "={{ ['pending', 'queued', 'running'].includes($json.status) && Date.now() - $('" + clock + "').first().json.started_at_ms < $('Training configuration').first().json.poll_timeout_ms }}",
                x + 880, 540),
            _node(profile, stopped, "stopAndError", {"errorType": "errorMessage", "errorMessage":
                "={{ 'Run ' + $('Create training run').first().json.id + ': " + stage + " stopped: ' + ($json.status || 'invalid bridge response') + '; ' + ($json.reason || $json.error || $json.detail || 'Polling exceeded 15 minutes or the stage returned an unexpected status. Inspect the saved stage status and logs.') + '; audit journal: ' + $('Training configuration').first().json.bridge_url + '/api/lab/runs/' + $('Create training run').first().json.id + '/journal' }}"},
                  x + 1100, 540),
        ]
        _connect(connections, previous, start)
        _connect(connections, start, accepted)
        _connect(connections, accepted, clock, 0)
        _connect(connections, accepted, stopped, 1)
        _connect(connections, clock, wait)
        _connect(connections, wait, poll)
        _connect(connections, poll, completed)
        _connect(connections, completed, active, 1)
        _connect(connections, active, wait, 0)
        _connect(connections, active, stopped, 1)
        previous = completed
    summary = "Read training run summary"
    nodes.append(_http(profile, summary, "GET", "={{ $('Training configuration').first().json.bridge_url + '/api/lab/runs/' + $('Create training run').first().json.id }}", 7620, 300))
    journal = _http(profile, "Read audit journal", "GET", "={{ $('Training configuration').first().json.bridge_url + '/api/lab/runs/' + $('Create training run').first().json.id + '/journal' }}", 7840, 300)
    journal["notes"] = "Read-only journal: entries, verified, validation_reason and legacy_unverified. Verification checks local hash/sequence links; it does not authenticate the reported actor or make storage tamper-proof."
    nodes.append(journal)
    _connect(connections, previous, summary, 0)
    _connect(connections, summary, "Read audit journal")
    return _workflow(profile, title, nodes, connections)


def _application(api_url: str, video_path: str) -> dict:
    scope = "application"
    nodes = [
        _node(scope, "Analyze video manually", "manualTrigger", {}, 0, 300),
        _set(scope, "Application configuration", {"api_url": api_url, "video_path": video_path,
             "started_at_ms": "={{ Date.now() }}", "poll_timeout_ms": POLL_TIMEOUT_MS}, 220, 300),
        _node(scope, "Read actual local video", "readWriteFile", {
            "operation": "read", "fileSelector": "={{ $('Application configuration').first().json.video_path }}",
            "options": {"dataPropertyName": "video"}}, 440, 300, 1.1),
        _http(scope, "Upload video and create analysis job", "POST", "={{ $('Application configuration').first().json.api_url + '/api/jobs' }}", 660, 300,
            sendBody=True, contentType="multipart-form-data", bodyParameters={"parameters": [
                {"parameterType": "formBinaryData", "name": "video", "inputDataFieldName": "video"},
                {"parameterType": "formData", "name": "settings", "value": json.dumps({
                    "classes": ["person", "bus"], "backend": "yolo", "tracker": "bytetrack",
                    "features": {"enabled": False}, "anticipation": {"enabled": False},
                    "alerts": {"enabled": False}}, separators=(",", ":"))},
            ]}),
        _wait(scope, "Wait for analysis 1s", 880, 300),
        _http(scope, "Read analysis status", "GET", "={{ $('Application configuration').first().json.api_url + '/api/jobs/' + $('Upload video and create analysis job').first().json.id }}", 1100, 300),
        _if(scope, "Analysis done?", "={{ $json.status === 'done' }}", 1320, 300),
        _if(scope, "Analysis active within 15m?", "={{ ['queued', 'running'].includes($json.status) && Date.now() - $('Application configuration').first().json.started_at_ms < $('Application configuration').first().json.poll_timeout_ms }}", 1320, 540),
        _node(scope, "Stop analysis with reason", "stopAndError", {"errorType": "errorMessage", "errorMessage":
            "={{ 'Analysis stopped: ' + ($json.status || 'invalid response') + '; ' + ($json.error || 'Polling exceeded 15 minutes or returned an unexpected status.') }}"}, 1540, 540),
        _http(scope, "Read actual track results", "GET", "={{ $('Application configuration').first().json.api_url + '/api/jobs/' + $('Upload video and create analysis job').first().json.id + '/tracks' }}", 1540, 300),
        _http(scope, "Read alerts for this file job", "GET", "={{ $('Application configuration').first().json.api_url + '/api/alerts' }}", 1760, 300,
            sendQuery=True, queryParameters={"parameters": [
                {"name": "source_kind", "value": "file"},
                {"name": "run_id", "value": "={{ $('Upload video and create analysis job').first().json.id }}"},
                {"name": "limit", "value": "100"},
            ]}),
        _note(scope, "Actual application inputs and results", "## APPLICATION — actual uploaded video\n"
            "**Owner:** MotionScope application API running with the actual pipeline processor.\n\n"
            "Set `video_path` to one video under the runtime's allowed input directory. Read/Write Files reads those bytes; "
            "HTTP Request uploads them as multipart field `video`. Missing files stop execution.\n\n"
            "Settings: person and bus detection, YOLO + ByteTrack. Forecasts, feature extraction and alerts are disabled. "
            "The final nodes retain actual track results and query alert history for this job; an empty alert page is expected. "
            "No frames, detections or alerts are fabricated.", -20, -30, 900, 280, 4),
        _note(scope, "Bounded analysis polling", "## Inspect the saved execution\n"
            "Poll queued/running jobs every second, for at most 15 minutes. Failure, cancellation or timeout stops with the API reason. "
            "Open **Read actual track results** to inspect tracks and **Read alerts for this file job** for the matching history page. "
            "All HTTP requests use loopback and a 30-second request timeout.", 900, -30, 1080, 250),
    ]
    connections = {}
    sequence = ["Analyze video manually", "Application configuration", "Read actual local video", "Upload video and create analysis job", "Wait for analysis 1s", "Read analysis status", "Analysis done?"]
    for source, target in zip(sequence, sequence[1:]):
        _connect(connections, source, target)
    _connect(connections, "Analysis done?", "Read actual track results", 0)
    _connect(connections, "Analysis done?", "Analysis active within 15m?", 1)
    _connect(connections, "Analysis active within 15m?", "Wait for analysis 1s", 0)
    _connect(connections, "Analysis active within 15m?", "Stop analysis with reason", 1)
    _connect(connections, "Read actual track results", "Read alerts for this file job")
    return _workflow(scope, "MotionScope — Application analysis (actual local video)", nodes, connections)


def build_workflows(bridge_url: str = DEFAULT_BRIDGE_URL, api_url: str = DEFAULT_API_URL,
                    video_path: str = VIDEO_PATH_PLACEHOLDER) -> list[dict]:
    """Return three fresh n8n-importable dictionaries, with stable workflow/node IDs."""
    bridge_url, api_url = _local_url(bridge_url), _local_url(api_url)
    return [_training("diagnostic", bridge_url), _training("real", bridge_url),
            _application(api_url, str(video_path))]


def write_workflows(directory: Path, **configuration) -> list[Path]:
    directory.mkdir(parents=True, exist_ok=True)
    paths = []
    for scope, workflow in zip(WORKFLOW_IDS, build_workflows(**configuration)):
        path = directory / WORKFLOW_FILES[scope]
        path.write_text(json.dumps(workflow, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        paths.append(path)
    return paths


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path(__file__).parent / "workflows")
    parser.add_argument("--bridge-url", default=DEFAULT_BRIDGE_URL)
    parser.add_argument("--api-url", default=DEFAULT_API_URL)
    parser.add_argument("--video-path", default=VIDEO_PATH_PLACEHOLDER)
    args = parser.parse_args()
    for path in write_workflows(args.output, bridge_url=args.bridge_url, api_url=args.api_url, video_path=args.video_path):
        print(path)


if __name__ == "__main__":
    main()
