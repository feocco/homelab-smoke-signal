# homelab-smoke-signal verification map

This directory is the source for the operator-facing behavior of homelab-smoke-signal. Read this index, then use the feature file as the recipe.

## Baseline preconditions

- Install the repo with `python -m pip install -e .` in a virtualenv.
- Start a run with `python .cursor/skills/verify-homelab-smoke-signal/scripts/verify.py launch`.
- Export `RUN_DIR` and `SERVICE_PORT` from that command's stdout.
- Run `python .cursor/skills/verify-homelab-smoke-signal/scripts/verify.py doctor --run-dir "$RUN_DIR"` and require exit 0.
- Drive only the process that launch started.

## Driving conventions

- Start every recipe from the baseline state unless its preconditions say otherwise.
- `GET /health` is the operator entry. `curl` is the request.
- Treat every command as literal. Keep quoted JSON text unchanged.
- The mode file in the run directory is the stand-in for a canary failure. It is not a production control.
- Do not delete `verify-artifacts/` during cleanup.

## Proof and skip reporting

- Save the request and the response body.
- Save the state file next to the response when the recipe changes outage state.
- Save `app.log` and `ha-notify-hits.txt` for the outage recipe.
- Record the feature id and the entry point with the artifacts.
- Report an unreachable path with the command and the missing precondition.
- Do not report a skipped entry point as verified through a different path.

## Feature entry contract

Each feature file starts with an H1 and one paragraph. It then uses these H2 headings, in order: `Sub-features`, `How to get to it (user POV)`, `Driving it with verify.py`, and `Gotchas`.

## Features

- [Health probe](./health-probe.md) covers `GET /health`, the unknown-path 404, and the image `HEALTHCHECK`.
- [Healthy check](./healthy-check.md) covers a passing catalog check and the state file.
- [Grafana outage](./grafana-outage.md) covers the outage text, the dry-run log line, and the skipped Home Assistant POST.
