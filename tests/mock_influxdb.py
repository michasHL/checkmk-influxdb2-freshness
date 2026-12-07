#!/usr/bin/env python3
# Copyright (C) 2026 Michael Kranz <michasHL> - License: GNU General Public License v2
"""Tiny stdlib stand-in for the InfluxDB 2.x /api/v2/query endpoint.

Used by the unit tests and by the CI container test. It answers the queries
built by build_flux_query() from a fixed data set and checks the API token.

Run standalone: python3 mock_influxdb.py --token T --data '{"power": ...}'
It prints the port it listens on and serves until killed.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import re
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

# {measurement: [[tag_value_or_null, "RFC3339 time"], ...]}
Data = dict[str, list[list[Any]]]


class MockInfluxDB:
    def __init__(self, token: str, org: str, data: Data) -> None:
        self.token = token
        self.org = org
        self.data = data
        self.requests: list[dict[str, Any]] = []
        handler = self._make_handler()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def __enter__(self) -> MockInfluxDB:
        self.thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.server.shutdown()
        self.server.server_close()

    def answer(self, flux: str) -> str:
        measurement = re.search(r'r\._measurement == "((?:[^"\\]|\\.)*)"', flux)
        tag = re.search(r'group\(columns: \["((?:[^"\\]|\\.)*)"\]\)', flux)
        rows = self.data.get(measurement.group(1) if measurement else "", [])
        if tag:
            latest: dict[str, str] = {}
            for value, ts in rows:
                if value is not None and ts > latest.get(value, ""):
                    latest[value] = ts
            tables = [f",_result,{i},{ts},{v}" for i, (v, ts) in enumerate(sorted(latest.items()))]
            header = f",result,table,_time,{tag.group(1)}"
        else:
            times = [ts for _value, ts in rows]
            tables = [f",_result,0,{max(times)}"] if times else []
            header = ",result,table,_time"
        return "\r\n".join([header, *tables]) + "\r\n\r\n" if tables else "\r\n"

    def _make_handler(self) -> type[BaseHTTPRequestHandler]:
        mock = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                pass

            def _send(self, code: int, body: str, ctype: str, extra: dict[str, str] | None = None):
                raw = body.encode()
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(raw)))
                for key, value in (extra or {}).items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self) -> None:  # noqa: N802
                parts = urllib.parse.urlsplit(self.path)
                flux = self.rfile.read(int(self.headers.get("Content-Length", "0"))).decode()
                mock.requests.append(
                    {"path": parts.path, "headers": dict(self.headers), "flux": flux}
                )
                if parts.path == "/redirect/api/v2/query":
                    self._send(307, "", "text/plain", {"Location": f"{mock.url}/api/v2/query"})
                    return
                if parts.path == "/echo/api/v2/query":
                    # A proxy that copies the Authorization header into its error.
                    auth = self.headers.get("Authorization")
                    self._send(401, json.dumps({"message": f"rejected {auth}"}), "application/json")
                    return
                if parts.path == "/reason/api/v2/query":
                    self.send_response(502, f"Bad {self.headers.get('Authorization')}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if parts.path == "/fluxerror/api/v2/query":
                    msg = "x" * 285 + " " + str(self.headers.get("Authorization"))
                    body = f",error,reference\r\n,{msg},\r\n"
                    self._send(200, body, "text/csv")
                    return
                if parts.path in ("/truncated/api/v2/query", "/interrupted/api/v2/query"):
                    self.send_response(200)
                    self.send_header("Content-Type", "text/csv")
                    if parts.path.startswith("/truncated"):
                        self.send_header("Content-Length", "1000")
                        body = b",result,table,_time\r\n"
                    else:
                        self.send_header("Transfer-Encoding", "chunked")
                        body = b"100\r\n,result,table,_time\r\n"
                    self.end_headers()
                    self.wfile.write(body)
                    self.close_connection = True
                    return
                if self.headers.get("Authorization") != f"Token {mock.token}":
                    msg = json.dumps({"code": "unauthorized", "message": "unauthorized access"})
                    self._send(401, msg, "application/json")
                    return
                org = urllib.parse.parse_qs(parts.query).get("org", [""])[0]
                if org != mock.org:
                    msg = json.dumps(
                        {"code": "not found", "message": f'organization name "{org}" not found'}
                    )
                    self._send(404, msg, "application/json")
                    return
                if "range(start: -" not in flux:
                    self._send(400, json.dumps({"message": "bad flux"}), "application/json")
                    return
                self._send(200, mock.answer(flux), "text/csv; charset=utf-8")

        return Handler


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--token", required=True)
    parser.add_argument("--org", default="demo")
    parser.add_argument("--data", default="{}")
    args = parser.parse_args()
    mock = MockInfluxDB(args.token, args.org, json.loads(args.data))
    print(mock.server.server_address[1], flush=True)
    with contextlib.suppress(KeyboardInterrupt):
        mock.server.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
