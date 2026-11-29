import json
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError

from homelab_smoke_signal.app import (
    CatalogClient,
    Config,
    JsonHttpClient,
    SmokeSignal,
    build_home_assistant_notification,
    format_failures,
    make_health_handler,
    outage_reason,
    update_state,
)


class FakeHttpClient:
    def __init__(self, responses=None, error=None):
        self.responses = responses or []
        self.error = error
        self.requests = []

    def request_json(self, url, *, headers=None, timeout=10):
        self.requests.append({"url": url, "headers": headers or {}, "timeout": timeout})
        if self.error:
            raise self.error
        return self.responses.pop(0)


def test_catalog_fetch_uses_bearer_token_and_writes_cache(tmp_path):
    payload = {
        "schema": "homelab-smoke-signal-targets.v1",
        "critical_canaries": [{"name": "Grafana", "url": "http://grafana/api/health"}],
        "runtime_services": [],
    }
    cache_path = tmp_path / "targets-cache.json"
    http = FakeHttpClient([payload])
    client = CatalogClient(
        "http://functions.local",
        "secret-token",
        cache_path,
        request_timeout_seconds=3,
        http_client=http,
    )

    loaded = client.load_targets()

    assert loaded == payload
    assert json.loads(cache_path.read_text()) == payload
    assert http.requests == [
        {
            "url": "http://functions.local/v1/catalog/smoke-signal-targets",
            "headers": {"Authorization": "Bearer secret-token"},
            "timeout": 3,
        }
    ]


def test_catalog_fetch_falls_back_to_cache_when_api_is_down(tmp_path):
    cached = {
        "schema": "homelab-smoke-signal-targets.v1",
        "critical_canaries": [{"name": "Grafana", "url": "http://grafana/api/health"}],
        "runtime_services": [],
    }
    cache_path = tmp_path / "targets-cache.json"
    cache_path.write_text(json.dumps(cached), encoding="utf-8")
    client = CatalogClient(
        "http://functions.local",
        "secret-token",
        cache_path,
        request_timeout_seconds=3,
        http_client=FakeHttpClient(error=URLError("connection refused")),
    )

    assert client.load_targets() == cached
    assert client.last_source == "cache"
    assert "connection refused" in client.last_error


def test_catalog_fetch_uses_cache_when_the_client_raises(tmp_path):
    cached = {
        "schema": "homelab-smoke-signal-targets.v1",
        "critical_canaries": [{"name": "Grafana", "url": "http://grafana/api/health"}],
        "runtime_services": [],
    }
    cache_path = tmp_path / "targets-cache.json"
    cache_path.write_text(json.dumps(cached), encoding="utf-8")
    client = CatalogClient(
        "http://functions.local",
        "secret-token",
        cache_path,
        request_timeout_seconds=3,
        http_client=FakeHttpClient(error=RuntimeError("decode failed")),
    )

    assert client.load_targets() == cached
    assert client.last_source == "cache"
    assert client.last_error == "decode failed"


def test_outage_reason_prefers_grafana_failure():
    config = Config()
    results = {
        "critical_canaries": [
            {"name": "Grafana", "ok": False},
            {"name": "Homepage", "ok": True},
        ],
        "runtime_services": [],
    }

    assert outage_reason(config, results) == "Grafana is unreachable"


def test_outage_reason_detects_broad_runtime_failure():
    config = Config(runtime_failure_ratio=0.5)
    results = {
        "critical_canaries": [{"name": "Grafana", "ok": True}],
        "runtime_services": [
            {"name": "Plant Monitor", "ok": False},
            {"name": "Hello NAS", "ok": False},
            {"name": "homelab-functions", "ok": True},
        ],
    }

    assert outage_reason(config, results) == "2 of 3 Mac runtime services are unreachable"


def test_format_failures_deduplicates_and_limits_names():
    results = {
        "critical_canaries": [{"name": "Grafana", "ok": False}],
        "runtime_services": [{"name": "Grafana", "ok": False}]
        + [
            {"name": f"Service {index}", "ok": False}
            for index in range(1, 10)
        ],
    }

    assert format_failures(results) == (
        "Grafana, Service 1, Service 2, Service 3, Service 4, Service 5, "
        "Service 6, Service 7, and 2 more"
    )


def test_build_home_assistant_notification_strips_notify_prefix():
    url, payload, headers = build_home_assistant_notification(
        ha_url="http://homeassistant:8123/",
        token="ha-token",
        notify_service="notify.mobile_app_pixel",
        title="Homelab Mac mini outage",
        message="Grafana is unreachable.",
    )

    assert url == "http://homeassistant:8123/api/services/notify/mobile_app_pixel"
    assert headers["Authorization"] == "Bearer ha-token"
    assert payload == {
        "title": "Homelab Mac mini outage",
        "message": "Grafana is unreachable.",
        "data": {
            "tag": "homelab-smoke-signal-mac-outage",
            "group": "homelab-smoke-signal",
        },
    }


def test_health_response_exposes_current_status(tmp_path):
    config = Config()
    catalog = CatalogClient(
        "http://functions.local",
        "secret-token",
        tmp_path / "targets-cache.json",
        request_timeout_seconds=3,
        http_client=FakeHttpClient(),
    )
    smoke_signal = SmokeSignal(config, catalog)
    smoke_signal.status.update({"ok": True, "message": "ok", "last_check": 123})
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_health_handler(smoke_signal))
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}/health") as response:
            payload = json.loads(response.read())
    finally:
        server.shutdown()
        thread.join()

    assert payload["ok"] is True
    assert payload["message"] == "ok"
    assert payload["last_check"] == 123


def test_health_probe_stays_http_200_when_targets_are_down(tmp_path):
    config = Config()
    catalog = CatalogClient(
        "http://functions.local",
        "secret-token",
        tmp_path / "targets-cache.json",
        request_timeout_seconds=3,
        http_client=FakeHttpClient(),
    )
    smoke_signal = SmokeSignal(config, catalog)
    smoke_signal.status.update(
        {
            "ok": False,
            "message": "Grafana is unreachable",
            "incident_active": True,
            "last_check": 456,
        }
    )
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_health_handler(smoke_signal))
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}/health") as response:
            payload = json.loads(response.read())
            content_type = response.headers["Content-Type"]
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}/status")
            raise AssertionError("expected HTTP 404 for a non-probe path")
        except HTTPError as exc:
            other_status = exc.code
    finally:
        server.shutdown()
        thread.join()

    assert content_type == "application/json"
    assert payload["ok"] is False
    assert payload["message"] == "Grafana is unreachable"
    assert payload["incident_active"] is True
    assert other_status == 404


class NotifyFailure(JsonHttpClient):
    def post_json(self, url, payload, *, headers=None, timeout=10):
        raise RuntimeError("ha down")


class ExplodingCatalog(CatalogClient):
    def __init__(self, cache_path: Path):
        super().__init__(
            "http://functions.local",
            "secret-token",
            cache_path,
            request_timeout_seconds=3,
        )
        self.calls = 0

    def load_targets(self):
        self.calls += 1
        raise RuntimeError("catalog exploded")


def test_notify_failure_records_the_error_and_returns(tmp_path, caplog):
    config = Config(
        state_path=str(tmp_path / "state.json"),
        notification_enabled=True,
        notification_dry_run=False,
        pending_seconds=0,
        repeat_interval_seconds=0,
        ha_url="http://homeassistant.local",
        ha_long_lived_token="ha-token",
        ha_notify_joe_service="notify.mobile_app_pixel",
    )
    results = {
        "critical_canaries": [{"name": "Grafana", "ok": False}],
        "runtime_services": [],
    }
    caplog.set_level("ERROR")

    outcome = update_state(
        config,
        "Grafana is unreachable",
        results,
        http_client=NotifyFailure(),
    )

    state = json.loads(Path(config.state_path).read_text(encoding="utf-8"))
    assert outcome["incident_active"] is True
    assert state["last_reason"] == "Grafana is unreachable"
    assert state["last_notification_error"] == "ha down"
    assert "Failed to send outage notification" in caplog.text


def test_watcher_loop_logs_and_continues_after_a_check_failure(tmp_path, monkeypatch, caplog):
    catalog = ExplodingCatalog(tmp_path / "targets-cache.json")
    config = Config(
        state_path=str(tmp_path / "state.json"),
        catalog_cache_path=str(tmp_path / "cache.json"),
        check_interval_seconds=0,
    )
    smoke_signal = SmokeSignal(config, catalog)

    def stop_after_second_check(_seconds):
        if catalog.calls >= 2:
            raise SystemExit

    monkeypatch.setattr("homelab_smoke_signal.app.time.sleep", stop_after_second_check)
    caplog.set_level("ERROR")
    try:
        smoke_signal.watcher_loop()
    except SystemExit:
        stopped = True
    else:
        stopped = False

    assert stopped
    assert catalog.calls >= 2
    assert smoke_signal.status["ok"] is False
    assert smoke_signal.status["message"] == "catalog exploded"
    assert "Smoke Signal check failed" in caplog.text


def test_image_healthcheck_calls_health_path():
    dockerfile = (Path(__file__).resolve().parents[1] / "Dockerfile").read_text(encoding="utf-8")

    assert "HEALTHCHECK" in dockerfile
    assert "/health" in dockerfile
    assert "SERVICE_PORT" in dockerfile
