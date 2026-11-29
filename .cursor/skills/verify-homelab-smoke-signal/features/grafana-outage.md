# Grafana outage

When the Grafana canary stops answering, `GET /health` names that outage. The process logs a dry-run phone alert and does not POST to Home Assistant.

## Sub-features

- `grafana-body` shows `"message": "Grafana is unreachable"`.
- `grafana-state` stores that reason and the failing target name.
- `grafana-dry-run` writes the dry-run log line and leaves the Home Assistant fixture with no POST.

## How to get to it (user POV)

- Request `GET /health` while Grafana is failing.
- Read the service log for the alert line.

## Driving it with verify.py

Preconditions:

- Launch has printed `RUN_DIR` and `SERVICE_PORT`.
- Doctor has exited 0.
- A healthy check has already been recorded for this run.

- **Fail the Grafana canary.** Run `printf '%s\n' grafana-down > "$RUN_DIR/mode"`. This stand-in makes the fixture return HTTP 500 for Grafana only.
- **Read the probe.** Poll `curl -sS "http://127.0.0.1:${SERVICE_PORT}/health"` until the JSON has `"ok": false`, `"message": "Grafana is unreachable"`, `"incident_active": true`, and `"failed_targets": "Grafana"`. HTTP status stays `200`.
- **Read the state file.** Open `$RUN_DIR/data/state.json`. `last_reason` is `Grafana is unreachable` and `last_failed_targets` contains `Grafana`.
- **Read the log.** Open `$RUN_DIR/app.log`. It contains `Notification dry run`.
- **Count notify posts.** Open `$RUN_DIR/ha-hits.txt`. The file is empty.
- **One-shot proof.** `health-grafana-down.json`, `health-grafana-down-state.json`, `app.log`, and an empty `ha-notify-hits.txt` in the evidence directory show the same results.

## Gotchas

- Writing the mode file is the stand-in for Grafana failing. Production has no mode file.
- The HTTP status stays 200 during the outage. The outage is the JSON `message`.
- `PENDING_SECONDS` is `0` in this run. The dry-run line appears on the first failing check. This does not prove the production five-minute wait.
- A non-empty `ha-hits.txt` means the dry-run still called Home Assistant. That is a failure even if the log line looks right.
- The process also logs `Sent outage notification` after the dry-run function returns. That line does not prove a POST. The empty hits file does.
- Homepage and Plant Monitor stay up in this recipe. A broad runtime failure is a different message and does not satisfy this file.
