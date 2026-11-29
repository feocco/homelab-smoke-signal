#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from importlib.metadata import version
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
FIXTURE = Path(__file__).resolve().parent / "fixture_server.py"
TOKEN = "verify-token"
APP_TOKEN = "homelab_smoke_signal.app"
FIXTURE_TOKEN = "fixture_server.py"
IMAGE = "homelab-smoke-signal:verify"


def require_package() -> str:
    try:
        import homelab_smoke_signal.app as app_module
    except ImportError as exc:
        raise SystemExit("Install this repo in the current interpreter: python -m pip install -e .") from exc
    return str(Path(app_module.__file__).resolve())


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def cmdline(pid: int) -> str:
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except FileNotFoundError:
        return ""
    return raw.replace(b"\x00", b" ").decode()


def pid_alive(pid: int, token: str) -> bool:
    text = cmdline(pid)
    if token not in text:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def pid_listens(pid: int, port: int) -> bool:
    inodes: set[str] = set()
    fd_dir = Path(f"/proc/{pid}/fd")
    if not fd_dir.exists():
        return False
    for entry in fd_dir.iterdir():
        try:
            target = os.readlink(entry)
        except OSError:
            continue
        if target.startswith("socket:[") and target.endswith("]"):
            inodes.add(target[len("socket:[") : -1])
    tcp = Path("/proc/net/tcp")
    if not tcp.exists():
        return False
    for line in tcp.read_text(encoding="utf-8").splitlines()[1:]:
        parts = line.split()
        local, state, inode = parts[1], parts[3], parts[9]
        local_port = int(local.split(":")[1], 16)
        if state == "0A" and local_port == port and inode in inodes:
            return True
    return False


def fetch_health(port: int) -> tuple[int, dict[str, object]]:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as response:
        body = response.read()
        payload = json.loads(body.decode("utf-8"))
        if not isinstance(payload, dict):
            raise RuntimeError("health payload is not a JSON object")
        return int(response.status), payload


def kill_pid(pid: int, token: str) -> None:
    if token not in cmdline(pid):
        return
    try:
        os.kill(pid, 15)
    except OSError:
        return
    for _ in range(25):
        if not pid_alive(pid, token):
            return
        time.sleep(0.1)
    if token in cmdline(pid):
        try:
            os.kill(pid, 9)
        except OSError:
            return


def read_run(run_dir: Path) -> dict[str, object]:
    return json.loads((run_dir / "run.json").read_text(encoding="utf-8"))


def write_run(run: dict[str, object]) -> None:
    path = Path(str(run["run_dir"])) / "run.json"
    path.write_text(json.dumps(run, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def start_fixture(run: dict[str, object]) -> None:
    log_handle = Path(str(run["fixture_log"])).open("w", encoding="utf-8")
    proc = subprocess.Popen(
        [
            sys.executable,
            str(FIXTURE),
            "--port-file",
            str(run["port_file"]),
            "--mode-file",
            str(run["mode_file"]),
            "--hits-file",
            str(run["hits_file"]),
            "--token",
            TOKEN,
        ],
        stdout=log_handle,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    run["fixture_pid"] = proc.pid
    deadline = time.monotonic() + 5
    port_file = Path(str(run["port_file"]))
    while time.monotonic() < deadline:
        if port_file.exists() and port_file.read_text(encoding="utf-8").strip():
            run["fixture_port"] = int(port_file.read_text(encoding="utf-8").strip())
            return
        if proc.poll() is not None:
            raise RuntimeError(f"fixture exited {proc.returncode}")
        time.sleep(0.05)
    raise RuntimeError("fixture did not write its port")


def app_env(run: dict[str, object], service_port: int) -> dict[str, str]:
    fixture_port = int(run["fixture_port"])
    data_dir = Path(str(run["data_dir"]))
    return {
        "PATH": os.environ.get("PATH", ""),
        "HOME": os.environ.get("HOME", ""),
        "LANG": "C.UTF-8",
        "PYTHONUNBUFFERED": "1",
        "HOMELAB_FUNCTIONS_URL": f"http://127.0.0.1:{fixture_port}",
        "HOMELAB_FUNCTIONS_TOKEN": TOKEN,
        "CATALOG_CACHE_PATH": str(data_dir / "cache.json"),
        "CATALOG_REFRESH_SECONDS": "1",
        "STATE_PATH": str(data_dir / "state.json"),
        "CHECK_INTERVAL_SECONDS": "1",
        "PENDING_SECONDS": "0",
        "REPEAT_INTERVAL_SECONDS": "28800",
        "REQUEST_TIMEOUT_SECONDS": "2",
        "NOTIFICATION_ENABLED": "true",
        "NOTIFICATION_DRY_RUN": "true",
        "SERVICE_HOST": "127.0.0.1",
        "SERVICE_PORT": str(service_port),
        "HA_URL": f"http://127.0.0.1:{fixture_port}",
        "HA_LONG_LIVED_TOKEN": "verify-ha",
        "HA_NOTIFY_JOE_SERVICE": "notify.mobile_app_pixel",
        "LOG_LEVEL": "INFO",
    }


def start_app(run: dict[str, object]) -> None:
    service_port = free_port()
    run["service_port"] = service_port
    log_handle = Path(str(run["app_log"])).open("w", encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, "-m", "homelab_smoke_signal.app"],
        env=app_env(run, service_port),
        cwd=str(ROOT),
        stdout=log_handle,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    run["app_pid"] = proc.pid


def log_text(run: dict[str, object]) -> str:
    path = Path(str(run["app_log"]))
    if not path.exists():
        return ""
    return path.read_text(encoding="utf-8", errors="replace")


def wait_health(
    run: dict[str, object],
    predicate: Callable[[dict[str, object]], bool],
    detail: str,
) -> dict[str, object]:
    deadline = time.monotonic() + 20
    last = ""
    while time.monotonic() < deadline:
        if not pid_alive(int(run["app_pid"]), APP_TOKEN):
            raise RuntimeError(f"app exited while waiting for {detail}\n{log_text(run)[-2000:]}")
        try:
            status, payload = fetch_health(int(run["service_port"]))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
            last = str(exc)
            time.sleep(0.2)
            continue
        if status == 200 and predicate(payload):
            return payload
        last = json.dumps(payload, sort_keys=True)
        time.sleep(0.2)
    raise RuntimeError(f"timed out waiting for {detail}: {last}\n{log_text(run)[-2000:]}")


def healthy(payload: dict[str, object]) -> bool:
    return payload.get("ok") is True and payload.get("message") == "ok" and payload.get("catalog_source") == "api"


def grafana_down(payload: dict[str, object]) -> bool:
    return (
        payload.get("ok") is False
        and payload.get("message") == "Grafana is unreachable"
        and payload.get("incident_active") is True
        and payload.get("catalog_source") == "api"
    )


def prepare() -> dict[str, object]:
    run_id = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + f"-{os.getpid()}"
    run_dir = Path("/tmp") / f"homelab-smoke-signal-verify-{run_id}"
    evidence = ROOT / "verify-artifacts" / "homelab-smoke-signal" / run_id
    data_dir = run_dir / "data"
    data_dir.mkdir(parents=True)
    evidence.mkdir(parents=True)
    mode_file = run_dir / "mode"
    mode_file.write_text("healthy\n", encoding="utf-8")
    hits_file = run_dir / "ha-hits.txt"
    hits_file.write_text("", encoding="utf-8")
    run: dict[str, object] = {
        "run_id": run_id,
        "run_dir": str(run_dir),
        "evidence_dir": str(evidence),
        "data_dir": str(data_dir),
        "mode_file": str(mode_file),
        "hits_file": str(hits_file),
        "port_file": str(run_dir / "fixture.port"),
        "app_log": str(run_dir / "app.log"),
        "fixture_log": str(run_dir / "fixture.log"),
        "app_token": APP_TOKEN,
        "fixture_token": FIXTURE_TOKEN,
        "module_path": require_package(),
        "package_version": version("homelab-smoke-signal"),
    }
    write_run(run)
    return run


def launch() -> dict[str, object]:
    run = prepare()
    try:
        start_fixture(run)
        start_app(run)
        write_run(run)
        wait_health(run, healthy, "healthy /health")
    except Exception:
        cleanup(run)
        raise
    write_run(run)
    print(f"run_dir={run['run_dir']}")
    print(f"evidence_dir={run['evidence_dir']}")
    print(f"service_port={run['service_port']}")
    print(f"module_path={run['module_path']}")
    return run


def doctor(run: dict[str, object]) -> None:
    app_pid = int(run["app_pid"])
    fixture_pid = int(run["fixture_pid"])
    service_port = int(run["service_port"])
    problems: list[str] = []
    if not pid_alive(app_pid, APP_TOKEN):
        problems.append("app pid is not the process this run started")
    if not pid_alive(fixture_pid, FIXTURE_TOKEN):
        problems.append("fixture pid is not the process this run started")
    if not pid_listens(app_pid, service_port):
        problems.append(f"app pid {app_pid} does not listen on {service_port}")
    status = 0
    payload: dict[str, object] = {}
    try:
        status, payload = fetch_health(service_port)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
        problems.append(f"GET /health failed: {exc}")
    if status != 200:
        problems.append(f"GET /health returned HTTP {status}")
    module_path = str(run["module_path"])
    if not module_path.endswith("homelab_smoke_signal/app.py"):
        problems.append(f"module path is {module_path}")
    lines = [
        f"package_version={run['package_version']}",
        f"module_path={module_path}",
        f"app_pid={app_pid}",
        f"fixture_pid={fixture_pid}",
        f"service_port={service_port}",
        f"health_http={status}",
        f"health_body={json.dumps(payload, sort_keys=True)}",
    ]
    text = "\n".join(lines) + "\n"
    evidence = Path(str(run["evidence_dir"]))
    evidence.mkdir(parents=True, exist_ok=True)
    (evidence / "doctor.txt").write_text(text, encoding="utf-8")
    print(text, end="")
    if problems:
        raise RuntimeError("; ".join(problems))


def snapshot(run: dict[str, object], name: str, payload: dict[str, object], status: int) -> None:
    evidence = Path(str(run["evidence_dir"]))
    (evidence / f"{name}.json").write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (evidence / f"{name}.http").write_text(f"{status}\n", encoding="utf-8")
    state_path = Path(str(run["data_dir"])) / "state.json"
    shutil.copyfile(state_path, evidence / f"{name}-state.json")
    print(f"GET http://127.0.0.1:{run['service_port']}/health")
    print(f"HTTP {status}")
    print(json.dumps(payload, sort_keys=True))


def drive(run: dict[str, object]) -> None:
    Path(str(run["mode_file"])).write_text("healthy\n", encoding="utf-8")
    payload = wait_health(run, healthy, "healthy /health")
    status, payload = fetch_health(int(run["service_port"]))
    snapshot(run, "health-ok", payload, status)
    state = json.loads((Path(str(run["evidence_dir"])) / "health-ok-state.json").read_text(encoding="utf-8"))
    if state.get("last_reason") != "" or state.get("active_since") is not None or not state.get("last_ok_at"):
        raise RuntimeError(f"healthy state file is {state}")
    Path(str(run["mode_file"])).write_text("grafana-down\n", encoding="utf-8")
    payload = wait_health(run, grafana_down, "Grafana is unreachable")
    status, payload = fetch_health(int(run["service_port"]))
    if "Notification dry run" not in log_text(run):
        raise RuntimeError(f"dry-run log line missing\n{log_text(run)[-2000:]}")
    hits = Path(str(run["hits_file"])).read_text(encoding="utf-8")
    if hits.strip():
        raise RuntimeError(f"Home Assistant fixture received posts: {hits}")
    snapshot(run, "health-grafana-down", payload, status)
    state = json.loads(
        (Path(str(run["evidence_dir"])) / "health-grafana-down-state.json").read_text(encoding="utf-8")
    )
    if state.get("last_reason") != "Grafana is unreachable" or "Grafana" not in str(state.get("last_failed_targets")):
        raise RuntimeError(f"outage state file is {state}")
    evidence = Path(str(run["evidence_dir"]))
    (evidence / "ha-notify-hits.txt").write_text(hits, encoding="utf-8")
    print("ha_notify_posts=0")
    print("log_has_dry_run=true")


def cleanup(run: dict[str, object]) -> None:
    if run.get("app_pid"):
        kill_pid(int(run["app_pid"]), APP_TOKEN)
    if run.get("fixture_pid"):
        kill_pid(int(run["fixture_pid"]), FIXTURE_TOKEN)
    evidence = Path(str(run["evidence_dir"]))
    evidence.mkdir(parents=True, exist_ok=True)
    app_log = Path(str(run["app_log"]))
    if app_log.exists():
        shutil.copyfile(app_log, evidence / "app.log")
    run_dir = Path(str(run["run_dir"]))
    if run_dir.exists():
        shutil.rmtree(run_dir)
    print(f"kept_evidence={evidence}")
    print("cleanup=ok")


def docker_bin() -> str | None:
    binary = shutil.which("docker")
    if binary is None:
        return None
    probe = subprocess.run([binary, "info"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if probe.returncode != 0:
        return None
    return binary


def run_image(module_path: str) -> None:
    binary = docker_bin()
    if binary is None:
        if os.environ.get("CI") == "true":
            raise RuntimeError("docker is required in CI")
        print("image=skipped")
        return
    run = prepare()
    container_id = ""
    try:
        start_fixture(run)
        write_run(run)
        service_port = free_port()
        run["service_port"] = service_port
        evidence = Path(str(run["evidence_dir"]))
        build = subprocess.run(
            [binary, "build", "-t", IMAGE, str(ROOT)],
            check=False,
            capture_output=True,
            text=True,
        )
        (evidence / "docker-build.log").write_text(build.stdout + build.stderr, encoding="utf-8")
        if build.returncode != 0:
            tail = (build.stdout + build.stderr)[-2000:]
            raise RuntimeError(f"docker build failed\n{tail}")
        print("docker_build=0")
        name = f"homelab-smoke-signal-verify-{run['run_id']}"
        env_items = app_env(run, service_port)
        env_items.pop("PATH", None)
        env_items.pop("HOME", None)
        env_items.pop("LANG", None)
        env_items["CATALOG_CACHE_PATH"] = "/tmp/smoke-signal-cache.json"
        env_items["STATE_PATH"] = "/tmp/smoke-signal-state.json"
        command = [
            binary,
            "run",
            "-d",
            "--network",
            "host",
            "--name",
            name,
            "--health-interval",
            "2s",
            "--health-timeout",
            "3s",
            "--health-start-period",
            "1s",
            "--health-retries",
            "8",
        ]
        for key, value in env_items.items():
            command.extend(["-e", f"{key}={value}"])
        command.append(IMAGE)
        started = subprocess.run(command, check=False, capture_output=True, text=True)
        if started.returncode != 0:
            raise RuntimeError(f"docker run failed\n{started.stderr}")
        container_id = started.stdout.strip()
        deadline = time.monotonic() + 40
        health_status = ""
        payload: dict[str, object] = {}
        status = 0
        while time.monotonic() < deadline:
            inspect = subprocess.run(
                [binary, "inspect", "-f", "{{.State.Health.Status}}", container_id],
                check=False,
                capture_output=True,
                text=True,
            )
            health_status = inspect.stdout.strip()
            try:
                status, payload = fetch_health(service_port)
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError):
                time.sleep(0.5)
                continue
            if health_status == "healthy" and status == 200 and healthy(payload):
                break
            time.sleep(0.5)
        else:
            logs = subprocess.run([binary, "logs", container_id], check=False, capture_output=True, text=True)
            raise RuntimeError(
                f"image health stayed {health_status} body={payload}\n{logs.stdout[-1500:]}\n{logs.stderr[-1500:]}"
            )
        (evidence / "image-health.json").write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        (evidence / "image-health.http").write_text(f"{status}\n", encoding="utf-8")
        (evidence / "docker-health.txt").write_text(health_status + "\n", encoding="utf-8")
        print(f"image_module_compared_with={module_path}")
        print(f"GET http://127.0.0.1:{service_port}/health")
        print(f"HTTP {status}")
        print(json.dumps(payload, sort_keys=True))
        print("docker_health=healthy")
    finally:
        if container_id:
            subprocess.run([docker_bin() or "docker", "rm", "-f", container_id], check=False, capture_output=True)
        cleanup(run)


def command_all() -> None:
    module_path = require_package()
    run = prepare()
    try:
        start_fixture(run)
        start_app(run)
        write_run(run)
        wait_health(run, healthy, "healthy /health")
        doctor(run)
        drive(run)
    finally:
        cleanup(run)
    run_image(module_path)
    print("result=pass")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("all")
    sub.add_parser("launch")
    for name in ("doctor", "drive", "cleanup"):
        item = sub.add_parser(name)
        item.add_argument("--run-dir", required=True)
    args = parser.parse_args(argv)
    command = args.command or "all"
    if command == "all":
        command_all()
    elif command == "launch":
        launch()
    else:
        run = read_run(Path(args.run_dir))
        if command == "doctor":
            doctor(run)
        elif command == "drive":
            drive(run)
        else:
            cleanup(run)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
