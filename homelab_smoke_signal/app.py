from __future__ import annotations

import json
import logging
import os
import pathlib
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


LOGGER = logging.getLogger("homelab-smoke-signal")
USER_AGENT = "homelab-smoke-signal/1"
TARGETS_PATH = "/v1/catalog/smoke-signal-targets"


def env_int(name: str, default: int) -> int:
    value = os.environ.get(name, "")
    if not value:
        return default
    return int(value)


def env_float(name: str, default: float) -> float:
    value = os.environ.get(name, "")
    if not value:
        return default
    return float(value)


def env_bool(name: str, default: bool) -> bool:
    value = os.environ.get(name, "")
    if not value:
        return default
    return value.lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Config:
    homelab_functions_url: str = "http://maclabs-mac-mini.taildf3445.ts.net:8091"
    homelab_functions_token: str = ""
    catalog_cache_path: str = "/app/data/smoke-signal-targets-cache.json"
    catalog_refresh_seconds: int = 300
    state_path: str = "/app/data/state.json"
    check_interval_seconds: int = 60
    pending_seconds: int = 300
    repeat_interval_seconds: int = 28800
    request_timeout_seconds: int = 10
    critical_canary_failures: int = 3
    runtime_failure_ratio: float = 0.5
    notification_enabled: bool = True
    notification_dry_run: bool = False
    service_host: str = "0.0.0.0"
    service_port: int = 8095
    ha_url: str = ""
    ha_long_lived_token: str = ""
    ha_notify_joe_service: str = ""
    log_level: str = "INFO"

    @classmethod
    def from_env(cls) -> "Config":
        return cls(
            homelab_functions_url=os.environ.get(
                "HOMELAB_FUNCTIONS_URL",
                "http://maclabs-mac-mini.taildf3445.ts.net:8091",
            ),
            homelab_functions_token=os.environ.get("HOMELAB_FUNCTIONS_TOKEN", ""),
            catalog_cache_path=os.environ.get(
                "CATALOG_CACHE_PATH",
                "/app/data/smoke-signal-targets-cache.json",
            ),
            catalog_refresh_seconds=env_int("CATALOG_REFRESH_SECONDS", 300),
            state_path=os.environ.get("STATE_PATH", "/app/data/state.json"),
            check_interval_seconds=env_int("CHECK_INTERVAL_SECONDS", 60),
            pending_seconds=env_int("PENDING_SECONDS", 300),
            repeat_interval_seconds=env_int("REPEAT_INTERVAL_SECONDS", 28800),
            request_timeout_seconds=env_int("REQUEST_TIMEOUT_SECONDS", 10),
            critical_canary_failures=env_int("CRITICAL_CANARY_FAILURES", 3),
            runtime_failure_ratio=env_float("RUNTIME_FAILURE_RATIO", 0.5),
            notification_enabled=env_bool("NOTIFICATION_ENABLED", True),
            notification_dry_run=env_bool("NOTIFICATION_DRY_RUN", False),
            service_host=os.environ.get("SERVICE_HOST", "0.0.0.0"),
            service_port=env_int("SERVICE_PORT", 8095),
            ha_url=os.environ.get("HA_URL", ""),
            ha_long_lived_token=os.environ.get("HA_LONG_LIVED_TOKEN", ""),
            ha_notify_joe_service=os.environ.get("HA_NOTIFY_JOE_SERVICE", ""),
            log_level=os.environ.get("LOG_LEVEL", "INFO"),
        )


class JsonHttpClient:
    def request_json(self, url: str, *, headers: dict[str, str] | None = None, timeout: int = 10) -> Any:
        request = urllib.request.Request(
            url,
            headers={"User-Agent": USER_AGENT, **(headers or {})},
            method="GET",
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read()
            if not 200 <= response.status < 300:
                raise RuntimeError(f"GET {url} returned HTTP {response.status}")
            return json.loads(body.decode("utf-8"))

    def post_json(
        self,
        url: str,
        payload: dict[str, Any],
        *,
        headers: dict[str, str] | None = None,
        timeout: int = 10,
    ) -> None:
        request = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "User-Agent": USER_AGENT,
                "Content-Type": "application/json",
                **(headers or {}),
            },
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            response.read(1024)
            if not 200 <= response.status < 300:
                raise RuntimeError(f"POST {url} returned HTTP {response.status}")


class CatalogClient:
    def __init__(
        self,
        homelab_functions_url: str,
        homelab_functions_token: str,
        cache_path: pathlib.Path,
        *,
        request_timeout_seconds: int,
        http_client: Any | None = None,
    ) -> None:
        self.homelab_functions_url = homelab_functions_url.rstrip("/")
        self.homelab_functions_token = homelab_functions_token
        self.cache_path = cache_path
        self.request_timeout_seconds = request_timeout_seconds
        self.http_client = http_client or JsonHttpClient()
        self.last_source = ""
        self.last_error = ""

    def load_targets(self) -> dict[str, Any]:
        try:
            payload = self.http_client.request_json(
                f"{self.homelab_functions_url}{TARGETS_PATH}",
                headers={"Authorization": f"Bearer {self.homelab_functions_token}"},
                timeout=self.request_timeout_seconds,
            )
            if not isinstance(payload, dict):
                raise RuntimeError("target payload must be a JSON object")
            write_json(self.cache_path, payload)
            self.last_source = "api"
            self.last_error = ""
            return payload
        except Exception as exc:  # noqa: BLE001 - cache fallback keeps outage checks alive.
            self.last_error = str(exc)
            cached = load_json(self.cache_path, None)
            if isinstance(cached, dict):
                self.last_source = "cache"
                return cached
            raise RuntimeError(f"Unable to load Smoke Signal targets: {exc}") from exc


def load_json(path: pathlib.Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default
    except json.JSONDecodeError as exc:
        LOGGER.warning("Ignoring invalid JSON at %s: %s", path, exc)
        return default


def write_json(path: pathlib.Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(path)


def check_target(target: dict[str, str], *, request_timeout_seconds: int) -> dict[str, Any]:
    started = time.monotonic()
    request = urllib.request.Request(
        target["url"],
        headers={"User-Agent": USER_AGENT},
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=request_timeout_seconds) as response:
            response.read(1024)
            duration = round(time.monotonic() - started, 3)
            return {
                "name": target["name"],
                "url": target["url"],
                "ok": 200 <= response.status < 400,
                "status": response.status,
                "duration_seconds": duration,
            }
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        duration = round(time.monotonic() - started, 3)
        return {
            "name": target["name"],
            "url": target["url"],
            "ok": False,
            "error": str(exc),
            "duration_seconds": duration,
        }


def outage_reason(config: Config, results: dict[str, list[dict[str, Any]]]) -> str:
    critical_failed = [result for result in results["critical_canaries"] if not result["ok"]]
    runtime_failed = [result for result in results["runtime_services"] if not result["ok"]]
    runtime_total = len(results["runtime_services"])
    critical_names = {result["name"] for result in critical_failed}

    if "Grafana" in critical_names or "grafana" in {name.lower() for name in critical_names}:
        return "Grafana is unreachable"

    if len(critical_failed) >= config.critical_canary_failures:
        return f"{len(critical_failed)} critical canaries are unreachable"

    if runtime_total and len(runtime_failed) / runtime_total > config.runtime_failure_ratio:
        return f"{len(runtime_failed)} of {runtime_total} Mac runtime services are unreachable"

    return ""


def format_failures(results: dict[str, list[dict[str, Any]]]) -> str:
    failed = [
        result["name"]
        for group in ("critical_canaries", "runtime_services")
        for result in results[group]
        if not result["ok"]
    ]
    unique = list(dict.fromkeys(failed))
    if len(unique) <= 8:
        return ", ".join(unique)
    return ", ".join(unique[:8]) + f", and {len(unique) - 8} more"


def build_home_assistant_notification(
    *,
    ha_url: str,
    token: str,
    notify_service: str,
    title: str,
    message: str,
) -> tuple[str, dict[str, Any], dict[str, str]]:
    service = notify_service
    if service.startswith("notify."):
        service = service.removeprefix("notify.")
    url = f"{ha_url.rstrip('/')}/api/services/notify/{service}"
    payload = {
        "title": title,
        "message": message,
        "data": {
            "tag": "homelab-smoke-signal-mac-outage",
            "group": "homelab-smoke-signal",
        },
    }
    headers = {"Authorization": f"Bearer {token}"}
    return url, payload, headers


def notify_home_assistant(config: Config, title: str, message: str, http_client: JsonHttpClient | None = None) -> None:
    if not config.notification_enabled:
        LOGGER.info("Notification disabled: %s - %s", title, message)
        return
    if config.notification_dry_run:
        LOGGER.info("Notification dry run: %s - %s", title, message)
        return
    if not config.ha_url or not config.ha_long_lived_token or not config.ha_notify_joe_service:
        LOGGER.error("Home Assistant notification settings are incomplete")
        return

    url, payload, headers = build_home_assistant_notification(
        ha_url=config.ha_url,
        token=config.ha_long_lived_token,
        notify_service=config.ha_notify_joe_service,
        title=title,
        message=message,
    )
    (http_client or JsonHttpClient()).post_json(
        url,
        payload,
        headers=headers,
        timeout=config.request_timeout_seconds,
    )


def update_state(
    config: Config,
    reason: str,
    results: dict[str, list[dict[str, Any]]],
    *,
    http_client: JsonHttpClient | None = None,
) -> dict[str, Any]:
    now = int(time.time())
    state_path = pathlib.Path(config.state_path)
    state = load_json(state_path, {})
    active_since = state.get("active_since")
    last_notified_at = int(state.get("last_notified_at") or 0)

    if not reason:
        state["active_since"] = None
        state["last_reason"] = ""
        state["last_ok_at"] = now
        write_json(state_path, state)
        return {"incident_active": False, "notified": False}

    if not active_since:
        active_since = now
        state["active_since"] = active_since

    elapsed = now - int(active_since)
    should_notify = elapsed >= config.pending_seconds and now - last_notified_at >= config.repeat_interval_seconds
    if should_notify:
        failures = format_failures(results)
        message = f"{reason}. Failing checks: {failures or 'unknown'}."
        try:
            notify_home_assistant(config, "Homelab Mac mini outage", message, http_client=http_client)
            state["last_notified_at"] = now
            state["last_notification_error"] = ""
            LOGGER.warning("Sent outage notification: %s", message)
        except Exception as exc:  # noqa: BLE001 - keep watcher alive.
            state["last_notification_error"] = str(exc)
            LOGGER.exception("Failed to send outage notification")

    state["last_reason"] = reason
    state["last_failed_targets"] = format_failures(results)
    write_json(state_path, state)
    return {"incident_active": True, "notified": should_notify}


class SmokeSignal:
    def __init__(self, config: Config, catalog_client: CatalogClient) -> None:
        self.config = config
        self.catalog_client = catalog_client
        self.current_targets: dict[str, Any] | None = None
        self.last_catalog_refresh_at = 0
        self.status: dict[str, Any] = {
            "ok": False,
            "message": "starting",
            "incident_active": False,
            "last_check": None,
            "catalog_source": "",
            "catalog_error": "",
        }
        self.lock = threading.Lock()

    def refresh_targets_if_needed(self) -> dict[str, Any]:
        now = int(time.time())
        if self.current_targets is None or now - self.last_catalog_refresh_at >= self.config.catalog_refresh_seconds:
            self.current_targets = self.catalog_client.load_targets()
            self.last_catalog_refresh_at = now
        return self.current_targets

    def run_once(self) -> dict[str, Any]:
        catalog = self.refresh_targets_if_needed()
        critical = list(catalog.get("critical_canaries") or [])
        runtime = list(catalog.get("runtime_services") or [])
        if not critical:
            raise RuntimeError("No critical canaries configured")

        results = {
            "critical_canaries": [
                check_target(target, request_timeout_seconds=self.config.request_timeout_seconds)
                for target in critical
            ],
            "runtime_services": [
                check_target(target, request_timeout_seconds=self.config.request_timeout_seconds)
                for target in runtime
            ],
        }
        reason = outage_reason(self.config, results)
        state_result = update_state(self.config, reason, results)
        status = {
            "ok": not bool(reason),
            "message": reason or "ok",
            "incident_active": state_result["incident_active"],
            "last_check": int(time.time()),
            "failed_targets": format_failures(results),
            "catalog_source": self.catalog_client.last_source,
            "catalog_error": self.catalog_client.last_error,
        }
        with self.lock:
            self.status.update(status)
        return status

    def watcher_loop(self) -> None:
        while True:
            try:
                status = self.run_once()
                LOGGER.info("Check complete: %s", status["message"])
            except Exception as exc:  # noqa: BLE001 - log and keep watcher alive.
                LOGGER.exception("Smoke Signal check failed")
                with self.lock:
                    self.status.update(
                        {
                            "ok": False,
                            "message": str(exc),
                            "incident_active": False,
                            "last_check": int(time.time()),
                            "catalog_source": self.catalog_client.last_source,
                            "catalog_error": self.catalog_client.last_error,
                        }
                    )
            time.sleep(self.config.check_interval_seconds)


def make_health_handler(smoke_signal: SmokeSignal) -> type[BaseHTTPRequestHandler]:
    class HealthHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path != "/health":
                self.send_error(404)
                return
            with smoke_signal.lock:
                payload = dict(smoke_signal.status)
            body = json.dumps(payload, sort_keys=True).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt: str, *args: Any) -> None:
            LOGGER.debug(fmt, *args)

    return HealthHandler


def main() -> None:
    config = Config.from_env()
    logging.basicConfig(
        level=getattr(logging, config.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(message)s",
    )
    catalog_client = CatalogClient(
        config.homelab_functions_url,
        config.homelab_functions_token,
        pathlib.Path(config.catalog_cache_path),
        request_timeout_seconds=config.request_timeout_seconds,
    )
    smoke_signal = SmokeSignal(config, catalog_client)
    thread = threading.Thread(target=smoke_signal.watcher_loop, daemon=True)
    thread.start()
    server = ThreadingHTTPServer((config.service_host, config.service_port), make_health_handler(smoke_signal))
    LOGGER.info("Serving health endpoint on %s:%s", config.service_host, config.service_port)
    server.serve_forever()


if __name__ == "__main__":
    main()
