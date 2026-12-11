#!/usr/bin/env python3
"""Install and operate this project's isolated, local n8n learning lab.

No shell commands or credentials are accepted from workflow HTTP requests.
Run with the project's ML-enabled Python environment.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "out" / "n8n-local"
RUNTIME = ROOT / "out" / "n8n-runtime"
INPUTS = ROOT / "out" / "n8n-inputs"
N8N_VERSION = "2.50.9"
BRIDGE = "http://127.0.0.1:8770"
EDITOR = "http://localhost:5678"


def folder(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        path.chmod(0o700)
    return path


def env(*, cli=False) -> dict[str, str]:
    value = os.environ.copy()
    value.update({
        "N8N_USER_FOLDER": str(folder(STATE / "user")),
        "N8N_LISTEN_ADDRESS": "127.0.0.1", "N8N_HOST": "localhost",
        "N8N_PORT": "5678", "N8N_PROTOCOL": "http",
        "N8N_EDITOR_BASE_URL": EDITOR + "/", "WEBHOOK_URL": EDITOR + "/",
        "N8N_DIAGNOSTICS_ENABLED": "false", "N8N_PERSONALIZATION_ENABLED": "false",
        "N8N_VERSION_NOTIFICATIONS_ENABLED": "false",
        "N8N_ENFORCE_SETTINGS_FILE_PERMISSIONS": "true",
        "N8N_DEFAULT_BINARY_DATA_MODE": "filesystem",
        "N8N_RESTRICT_FILE_ACCESS_TO": str(folder(INPUTS)),
        "EXECUTIONS_DATA_SAVE_ON_ERROR": "all", "EXECUTIONS_DATA_SAVE_ON_SUCCESS": "all",
        "EXECUTIONS_DATA_SAVE_ON_PROGRESS": "true",
        "GENERIC_TIMEZONE": "Asia/Almaty", "TZ": "Asia/Almaty",
    })
    if cli:
        # A CLI worker must not compete with the editor's internal runner broker.
        value["N8N_RUNNERS_BROKER_PORT"] = "5681"
    return value


def n8n_command(*args: str) -> list[str]:
    main = RUNTIME / "node_modules" / "n8n" / "bin" / "n8n"
    node = shutil.which("node")
    if not main.is_file() or not node:
        raise RuntimeError("Run `python n8n/manage.py install` first; Node.js 24 is required.")
    return [node, str(main), *args]


def install() -> None:
    npm = shutil.which("npm")
    node = shutil.which("node")
    if not npm or not node:
        raise RuntimeError("Install Node.js 24 from its official distribution, then retry.")
    version = subprocess.check_output([node, "--version"], text=True).strip()
    if int(version.lstrip("v").split(".")[0]) != 24:
        raise RuntimeError(f"This pinned runtime is verified with Node.js 24; detected {version}.")
    folder(RUNTIME)
    package = {"name": "motionscope-n8n-runtime", "private": True,
               "version": "0.1.0", "dependencies": {"n8n": N8N_VERSION}}
    (RUNTIME / "package.json").write_text(json.dumps(package, indent=2) + "\n")
    subprocess.run([npm, "install", "--no-audit", "--no-fund"], cwd=RUNTIME, check=True)
    print(f"Installed isolated n8n {N8N_VERSION}; no global npm installation was changed.")


def get_json(url: str):
    with urlopen(url, timeout=3) as response:
        return json.load(response)


def healthy(url: str) -> bool:
    try:
        with urlopen(url, timeout=2) as response:
            return response.status == 200
    except (OSError, URLError):
        return False


def process_start(pid: int) -> str | None:
    if os.name == "nt":
        return None
    result = subprocess.run(["ps", "-p", str(pid), "-o", "lstart="], text=True, capture_output=True)
    return result.stdout.strip() or None


def start_service(name: str, command: list[str], url: str, environment: dict[str, str]) -> None:
    record = folder(STATE) / f"{name}.json"
    if healthy(url):
        if record.is_file():
            metadata = json.loads(record.read_text())
            if (metadata.get("command") == command and os.name != "nt"
                    and metadata.get("start") and process_start(int(metadata["pid"])) == metadata["start"]):
                print(f"{name} is responding at {url}")
                return
        raise RuntimeError(f"{url} is already occupied by another service; nothing was stopped.")
    log_path = STATE / f"{name}.log"
    with log_path.open("a") as log:
        child = subprocess.Popen(command, cwd=ROOT, env=environment, stdout=log,
                                 stderr=subprocess.STDOUT, start_new_session=(os.name != "nt"))
    record.write_text(json.dumps({"pid": child.pid, "start": process_start(child.pid),
                                  "command": command, "log": str(log_path)}, indent=2) + "\n")
    end = time.monotonic() + 45
    while time.monotonic() < end:
        if healthy(url):
            print(f"Started {name}: {url}")
            return
        if child.poll() is not None:
            tail = log_path.read_text(errors="replace").splitlines()[-15:]
            raise RuntimeError(f"{name} exited; inspect {log_path}\n" + "\n".join(tail))
        time.sleep(0.25)
    raise RuntimeError(f"{name} is still starting. Inspect {log_path}; no second process was started.")


def start_bridge() -> None:
    bridge_env = os.environ.copy()
    bridge_env.setdefault("MOVDET_LAB_RUNS_DIR", str(folder(ROOT / "out" / "lab-runs")))
    start_service("bridge", [sys.executable, "-m", "uvicorn", "src.orchestration.app:app",
                            "--host", "127.0.0.1", "--port", "8770"],
                  BRIDGE + "/api/lab/status", bridge_env)


def start_editor() -> None:
    start_service("editor", n8n_command("start"), EDITOR + "/healthz", env())
    print(f"Open {EDITOR}. Complete local owner setup yourself if prompted; keep your password private.")


def stop_service(name: str) -> None:
    record = STATE / f"{name}.json"
    if not record.is_file():
        print(f"No managed {name} process recorded.")
        return
    metadata = json.loads(record.read_text())
    pid = int(metadata["pid"])
    current = process_start(pid)
    if os.name != "nt" and (not current or current != metadata.get("start")):
        print(f"The recorded {name} process has ended; no process was stopped.")
        return
    if os.name == "nt":
        raise RuntimeError("Use Task Manager to stop the recorded local process on Windows after checking its PID.")
    os.killpg(pid, signal.SIGTERM)
    end = time.monotonic() + 10
    while time.monotonic() < end:
        if process_start(pid) != metadata.get("start"):
            print(f"Stopped the managed {name} process group {pid}; data was preserved.")
            return
        time.sleep(0.1)
    raise RuntimeError(f"{name} has not finished its graceful stop; inspect its log before restarting.")


def load_generator():
    source = ROOT / "n8n" / "generate_workflows.py"
    specification = importlib.util.spec_from_file_location("motionscope_n8n_flows", source)
    if specification is None or specification.loader is None:
        raise RuntimeError("Workflow generator is missing.")
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    return module


def import_workflows(video: str | None = None, api_url: str = "http://127.0.0.1:8768") -> list[dict]:
    generator = load_generator()
    video_path = None
    if video:
        source = Path(video).expanduser().resolve(strict=True)
        if not source.is_file() or source.suffix.lower() not in {".mp4", ".mov", ".avi", ".mkv"}:
            raise RuntimeError("Choose an existing local video file.")
        destination = folder(INPUTS) / "analysis-input" / source.name
        folder(destination.parent)
        if source != destination:
            shutil.copy2(source, destination)
        video_path = str(destination)
    flows = generator.build_workflows(bridge_url=BRIDGE, api_url=api_url,
                                      video_path=video_path or str(INPUTS / "choose-your-video.mp4"))
    directory = folder(STATE / "imports")
    for workflow in flows:
        target = directory / (workflow["id"] + ".json")
        target.write_text(json.dumps(workflow, indent=2) + "\n")
        log_path = directory / (workflow["id"] + "-import.log")
        with log_path.open("w") as log:
            completed = subprocess.run(n8n_command("import:workflow", "--input", str(target)),
                                       cwd=ROOT, env=env(cli=True), stdout=log, stderr=subprocess.STDOUT)
        if completed.returncode:
            raise RuntimeError(f"Import failed; inspect {log_path}")
        print(f"Imported {workflow['name']} (initialization log: {log_path})")
    (STATE / "workflow-index.json").write_text(json.dumps(
        [{"id": item["id"], "name": item["name"]} for item in flows], indent=2) + "\n")
    print("Imported workflows into this project's private local n8n state; none were published.")
    return flows


def run_workflow(kind: str) -> None:
    index_file = STATE / "workflow-index.json"
    if not index_file.is_file():
        raise RuntimeError("Import workflows first.")
    index = json.loads(index_file.read_text())
    keyword = {"diagnostic": "diagnostic", "real": "real", "analysis": "analysis"}[kind]
    workflow = next((x for x in index if keyword in x["name"].lower()), None)
    if not workflow:
        raise RuntimeError(f"No {kind} workflow was imported.")
    start_bridge()
    log_path = folder(STATE / "executions") / (kind + "-" + time.strftime("%Y%m%d-%H%M%S") + ".log")
    print(f"Executing {workflow['name']}; full node outputs: {log_path}", flush=True)
    with log_path.open("w") as log:
        completed = subprocess.run(n8n_command("execute", "--id", workflow["id"]),
                                   cwd=ROOT, env=env(cli=True), stdout=log, stderr=subprocess.STDOUT)
    print(f"n8n exited with code {completed.returncode}; execution log: {log_path}")
    if completed.returncode:
        print("\n".join(log_path.read_text(errors="replace").splitlines()[-15:]))
        raise SystemExit(completed.returncode)


def status() -> None:
    result: dict = {"n8n": {"url": EDITOR, "healthy": healthy(EDITOR + "/healthz")},
                    "bridge": {"url": BRIDGE, "healthy": healthy(BRIDGE + "/api/lab/status")}}
    if result["bridge"]["healthy"]:
        result["lab"] = get_json(BRIDGE + "/api/lab/status")
    print(json.dumps(result, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["install", "import", "bridge", "start", "start-all",
                                            "status", "stop", "run-diagnostic", "run-real", "run-analysis"])
    parser.add_argument("--video", help="Local application-test video copied into the restricted input directory.")
    parser.add_argument("--api-url", default="http://127.0.0.1:8768", help="Loopback application backend URL used by the imported analysis workflow.")
    arguments = parser.parse_args()
    try:
        if arguments.command == "install": install()
        elif arguments.command == "import": import_workflows(arguments.video, arguments.api_url)
        elif arguments.command == "bridge": start_bridge()
        elif arguments.command == "start": start_editor()
        elif arguments.command == "start-all":
            start_bridge()
            start_editor()
        elif arguments.command == "status": status()
        elif arguments.command == "stop":
            stop_service("editor")
            stop_service("bridge")
        elif arguments.command.startswith("run-"):
            run_workflow(arguments.command.removeprefix("run-"))
    except (RuntimeError, OSError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
