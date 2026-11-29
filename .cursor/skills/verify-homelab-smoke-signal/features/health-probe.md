# Health probe

An operator, or the deploy check, requests `GET /health`. The process answers HTTP 200 with a JSON object while it is serving. Other paths answer HTTP 404.

## Sub-features

- `health-live` returns HTTP 200 and JSON with `ok`, `message`, and `last_check`.
- `health-closed` returns HTTP 404 for any path other than `/health`.
- `health-image` reports the container health status as `healthy` after the image `HEALTHCHECK` requests `/health`.

## How to get to it (user POV)

- Request `GET /health` on the service port.
- Read the container health status after `docker run`.

## Driving it with verify.py

Preconditions:

- Launch has printed `RUN_DIR` and `SERVICE_PORT`.
- Doctor has exited 0 for that `RUN_DIR`.
- The JSON `message` is `ok`.

- **Request the probe.** Run `curl -sS -D - "http://127.0.0.1:${SERVICE_PORT}/health"`. The status is `200` and the body contains `"message": "ok"` and `"catalog_source": "api"`.
- **Request another path.** Run `curl -sS -o /dev/null -w "%{http_code}" "http://127.0.0.1:${SERVICE_PORT}/status"`. The code is `404`.
- **Read the doctor record.** Open `doctor.txt` in the evidence directory. It lists the app pid, `health_http=200`, and a module path ending in `homelab_smoke_signal/app.py`.
- **Image probe.** Run `python .cursor/skills/verify-homelab-smoke-signal/scripts/verify.py` on a machine with docker. A later evidence directory contains `docker-health.txt` with `healthy` and `image-health.json` with `"message": "ok"`.

## Gotchas

- HTTP 200 with `"ok": false` means the process is up and a target is down. Do not treat that response as a failed probe.
- The handler speaks HTTP/1.0. Expect `HTTP/1.0 200 OK`.
- `health-image` does not run when docker is missing and `CI` is not `true`. The command prints `image=skipped`. That is not a pass for the image probe.
- The image phase uses a second run id. Do not look for `docker-health.txt` in the process-phase evidence directory.
