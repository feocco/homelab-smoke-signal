#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port-file", required=True)
    parser.add_argument("--mode-file", required=True)
    parser.add_argument("--hits-file", required=True)
    parser.add_argument("--token", required=True)
    args = parser.parse_args()
    mode_file = Path(args.mode_file)
    hits_file = Path(args.hits_file)
    token = args.token

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            path = self.path.split("?", 1)[0]
            if path == "/v1/catalog/smoke-signal-targets":
                self.catalog()
                return
            if path == "/targets/grafana":
                mode = mode_file.read_text(encoding="utf-8").strip() if mode_file.exists() else "healthy"
                if mode == "grafana-down":
                    self.respond(500, b"")
                    return
                self.respond(200, b"ok\n")
                return
            if path in {"/targets/homepage", "/targets/plant-monitor"}:
                self.respond(200, b"ok\n")
                return
            self.respond(404, b"")

        def do_POST(self) -> None:
            path = self.path.split("?", 1)[0]
            length = int(self.headers.get("Content-Length", "0") or "0")
            body = self.rfile.read(length) if length else b""
            if path.startswith("/api/services/notify/"):
                with hits_file.open("a", encoding="utf-8") as handle:
                    handle.write(body.decode("utf-8") + "\n")
                self.respond(200, b"")
                return
            self.respond(404, b"")

        def catalog(self) -> None:
            if self.headers.get("Authorization", "") != f"Bearer {token}":
                self.respond(401, b"")
                return
            port = self.server.server_address[1]
            base = f"http://127.0.0.1:{port}"
            payload = {
                "schema": "homelab-smoke-signal-targets.v1",
                "critical_canaries": [
                    {"name": "Grafana", "url": f"{base}/targets/grafana"},
                    {"name": "Homepage", "url": f"{base}/targets/homepage"},
                ],
                "runtime_services": [
                    {"name": "Plant Monitor", "url": f"{base}/targets/plant-monitor"},
                ],
            }
            self.respond(200, json.dumps(payload).encode("utf-8"), "application/json")

        def respond(self, status: int, body: bytes, content_type: str = "text/plain") -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt: str, *log_args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    Path(args.port_file).write_text(str(server.server_address[1]), encoding="utf-8")
    server.serve_forever()


if __name__ == "__main__":
    main()
