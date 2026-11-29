# Healthy check

When the catalog canaries answer, `GET /health` says the check passed and the state file records the time.

## Sub-features

- `healthy-body` shows `"ok": true` and `"message": "ok"`.
- `healthy-state` writes `last_ok_at` and clears the outage fields.

## How to get to it (user POV)

- Request `GET /health` after the process has completed a check.
- Read the state file named by `STATE_PATH` for that run.

## Driving it with verify.py

Preconditions:

- Launch has printed `RUN_DIR` and `SERVICE_PORT`.
- Doctor has exited 0.
- The run mode file contains `healthy`.

- **Read the probe.** Run `curl -sS "http://127.0.0.1:${SERVICE_PORT}/health"`. The JSON has `"ok": true`, `"message": "ok"`, `"incident_active": false`, and `"catalog_source": "api"`.
- **Read the state file.** Open `$RUN_DIR/data/state.json`. `last_reason` is `""`, `active_since` is `null`, and `last_ok_at` is a positive integer.
- **One-shot proof.** Run `python .cursor/skills/verify-homelab-smoke-signal/scripts/verify.py`. The process evidence directory contains `health-ok.json` and `health-ok-state.json` with those values.

## Gotchas

- `last_check` is null until the first check finishes. Do not accept a body whose `message` is `starting`.
- `catalog_source` must be `api` for this recipe. `cache` means the fixture catalog was not fetched.
- Cleanup deletes `$RUN_DIR`. Copy `state.json` into the evidence directory before cleanup if you are driving by hand.
