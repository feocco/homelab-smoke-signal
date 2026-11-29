# homelab-smoke-signal

`homelab-smoke-signal` is the small NAS-side outage alarm for Joe Feocco's
homelab monitoring stack.

Grafana remains the main monitoring and alerting system. Smoke Signal only
watches enough from outside the Mac mini Docker path to warn when Grafana or the
Mac runtime stack is broadly unavailable.

## Runtime Behavior

- Fetches Smoke Signal targets from `homelab-functions`.
- Caches the last successful target payload in `/app/data`.
- Keeps checking cached targets if Mac-hosted `homelab-functions` is down.
- Sends one grouped phone alert directly through Home Assistant.
- Repeats notifications no more often than every 8 hours by default.
- Exposes `GET /health` on port `8095`.

## Configuration

Required secrets:

```text
HOMELAB_FUNCTIONS_TOKEN=replace_me
HA_URL=replace_me
HA_LONG_LIVED_TOKEN=replace_me
HA_NOTIFY_JOE_SERVICE=notify.mobile_app_pixel
```

Common non-secret settings:

```text
HOMELAB_FUNCTIONS_URL=http://maclabs-mac-mini.taildf3445.ts.net:8091
CATALOG_REFRESH_SECONDS=300
CATALOG_CACHE_PATH=/app/data/smoke-signal-targets-cache.json
STATE_PATH=/app/data/state.json
CHECK_INTERVAL_SECONDS=60
PENDING_SECONDS=300
REPEAT_INTERVAL_SECONDS=28800
```

Set `REPEAT_INTERVAL_SECONDS=172800` for a 48-hour vacation repeat window.

## Development

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[test]'
python -m pytest
python -m ruff check .
python -m pyright
python .cursor/skills/verify-homelab-smoke-signal/scripts/verify.py
docker build .
```

The public image is published to:

```text
ghcr.io/feocco/homelab-smoke-signal:latest
```

Runtime deploy configuration belongs in the private `homelab-config` repo.
