---
name: verify-homelab-smoke-signal
description: "Drive homelab-smoke-signal over HTTP. Use to start the real process, request GET /health, and prove the outage status an operator sees, without Home Assistant, the NAS, or the Mac mini."
---

# Verify homelab-smoke-signal

The operator-facing behavior is `GET /health` on the service port. The JSON body reports whether the watched targets look up. HTTP 200 means this process is serving. A target outage stays in the body, with `"ok": false`.

Run every command from the repo root. Use the virtualenv interpreter so `sys.executable -m homelab_smoke_signal.app` is the installed entry point.

## Launch

Create the virtualenv once:

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e .
```

Start one isolated run:

```bash
python .cursor/skills/verify-homelab-smoke-signal/scripts/verify.py launch
```

Launch is finished when the command prints `run_dir`, `service_port`, and a `module_path` that ends in `homelab_smoke_signal/app.py`. The script waits until `GET /health` returns `"message": "ok"` after a real catalog fetch and target check. A process that only accepts TCP is not ready.

The script writes `run.json` in the printed `run_dir`. Each launch uses a new `/tmp` directory, a new evidence directory, and port 0. Two launches can run at the same time. Do not drive a process this launch did not start.

Tear down with Cleanup. The one-shot command below includes teardown.

## Doctor

```bash
python .cursor/skills/verify-homelab-smoke-signal/scripts/verify.py doctor --run-dir "$RUN_DIR"
```

Set `RUN_DIR` to the `run_dir` launch printed. Doctor exits 0 only when all of these are true:

- The app pid is alive and its command line contains `homelab_smoke_signal.app`.
- That pid listens on `service_port`.
- `GET /health` returns HTTP 200.
- The installed module path ends in `homelab_smoke_signal/app.py`.

Doctor writes `doctor.txt` under the run's evidence directory. Run doctor again before a drive when a request fails.

## Drive

```bash
python .cursor/skills/verify-homelab-smoke-signal/scripts/verify.py drive --run-dir "$RUN_DIR"
```

Drive checks the health probe, the healthy state file, and the Grafana outage text. The feature files have the `curl` commands and the expected JSON. Drive exits non-zero when the body, the state file, the dry-run log line, or the Home Assistant fixture count is wrong.

`python .cursor/skills/verify-homelab-smoke-signal/scripts/verify.py` runs launch, doctor, drive, cleanup, and then the image check.

## Evidence

Proof is stored at `verify-artifacts/homelab-smoke-signal/<run-id>/`. The directory is gitignored. Cleanup does not delete it.

A passing process run leaves these files:

- `doctor.txt`
- `health-ok.json`, `health-ok.http`, `health-ok-state.json`
- `health-grafana-down.json`, `health-grafana-down.http`, `health-grafana-down-state.json`
- `ha-notify-hits.txt` (empty)
- `app.log`

When docker is available, a second run id holds `docker-build.log`, `image-health.json`, `image-health.http`, and `docker-health.txt`. `docker-health.txt` must contain `healthy`.

Capture the command and the HTTP body, not only the final JSON. The state file is the side effect. `ha-notify-hits.txt` is the side effect the dry-run must skip. An empty file is the proof that no notify POST was made. Do not treat the name `NOTIFICATION_DRY_RUN` as that proof.

Save the stdout of the verify command with the evidence directory.

## Cleanup

```bash
python .cursor/skills/verify-homelab-smoke-signal/scripts/verify.py cleanup --run-dir "$RUN_DIR"
```

Cleanup sends SIGTERM, then SIGKILL, to the app pid and the fixture pid from `run.json`. It skips a pid whose command line does not contain the token stored for that pid. It does not kill by process name. It deletes the `/tmp` run directory and leaves the evidence directory.

The image phase removes only the container id that phase started, with `docker rm -f` on that id.

After a failed launch or drive, run cleanup before the next attempt so the fixture and the app do not keep the ports.

## Helpers

Both scripts are executable.

- `python .cursor/skills/verify-homelab-smoke-signal/scripts/verify.py` runs the full proof.
- `python .cursor/skills/verify-homelab-smoke-signal/scripts/verify.py launch`
- `python .cursor/skills/verify-homelab-smoke-signal/scripts/verify.py doctor --run-dir "$RUN_DIR"`
- `python .cursor/skills/verify-homelab-smoke-signal/scripts/verify.py drive --run-dir "$RUN_DIR"`
- `python .cursor/skills/verify-homelab-smoke-signal/scripts/verify.py cleanup --run-dir "$RUN_DIR"`

`fixture_server.py` is started by `verify.py`. Do not run it yourself.

## Stand-in limits

This run does not contact the NAS, the Mac mini, or Home Assistant. The local fixture stands in for those peers.

- The fixture serves the catalog and the Grafana, Homepage, and Plant Monitor URLs. Production reads those from `homelab-functions` and the real canary URLs.
- `NOTIFICATION_DRY_RUN=true` and `HA_URL` point at the fixture. Production uses `NOTIFICATION_DRY_RUN=false` and the real Home Assistant URL. The empty hits file proves this run did not POST.
- `SERVICE_HOST=127.0.0.1`. Production binds `0.0.0.0`.
- `CHECK_INTERVAL_SECONDS=1`, `CATALOG_REFRESH_SECONDS=1`, and `PENDING_SECONDS=0`. Production uses 60, 300, and 300. This run does not wait five minutes.
- `docker build` and `docker run --network host` prove the image `HEALTHCHECK` when docker is installed. GitHub Actions sets `CI=true`, and a missing docker binary fails the run there. A laptop without docker skips the image phase and prints `image=skipped`. That skip does not prove the image.

When the health route or the JSON fields change, update this skill with `/maintain-verification-skill`.
