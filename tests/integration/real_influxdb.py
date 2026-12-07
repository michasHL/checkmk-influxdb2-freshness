#!/usr/bin/env python3
# Copyright (C) 2026 Michael Kranz <michasHL> - License: GNU General Public License v2
"""End-to-end check of both collectors against a real InfluxDB 2.x server.

Usage: real_influxdb.py <base-url>
The server must be fresh (not set up yet); this script runs the initial setup,
writes sample points (including names with quotes and ${...}) and checks what
the special agent and the agent plugin report. Used by CI; stdlib only.
Set PLUGIN_PYTHON to run the agent plugin with another interpreter, for
example tests/integration/docker_python.sh.
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[2]
SPECIAL_AGENT = (
    ROOT / "cmk_addons_plugins/influxdb2_freshness/special_agent/agent_influxdb2_freshness.py"
)
AGENT_PLUGIN = ROOT / "agents/plugins/mk_influxdb2_freshness"
TOKEN = "ci-admin-token-not-secret"
ORG = "ci-org"
BUCKET = "fresh-bucket"
ODD_MEASUREMENT = 'we"ird${x}'
ODD_TAG = 'ta"g'


def call(url: str, path: str, body: bytes, ctype: str, token: str | None = None) -> None:
    headers = {"Content-Type": ctype}
    if token:
        headers["Authorization"] = f"Token {token}"
    req = urllib.request.Request(url + path, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=30) as resp:
        resp.read()


def wait_ready(url: str) -> None:
    for _ in range(60):
        try:
            with urllib.request.urlopen(url + "/health", timeout=2) as resp:
                if resp.status == 200:
                    return
        except OSError:
            pass
        time.sleep(1)
    raise SystemExit("InfluxDB did not become ready")


def seed(url: str, now: int) -> None:
    setup = {
        "username": "ci",
        "password": "ci-password-123",
        "org": ORG,
        "bucket": BUCKET,
        "token": TOKEN,
    }
    call(url, "/api/v2/setup", json.dumps(setup).encode(), "application/json")
    lines = [
        f"power,id=site-a value=1 {now - 600}123400000",  # .1234 s, odd precision
        f"power,id=site-a value=2 {now - 3600}000000000",
        f"power,id=site-b value=3 {now - 7200}000000000",
        f"power value=4 {now - 60}000000000",
        f"energy,id=site-a value=5 {now - 3 * 86400}000000000",
        f"energy,id=site-a value=6 {now - 30 * 86400}000000000",
        f"{ODD_MEASUREMENT},{ODD_TAG}=v1 value=7 {now - 120}000000000",
    ]
    call(
        url,
        f"/api/v2/write?org={ORG}&bucket={BUCKET}&precision=ns",
        "\n".join(lines).encode(),
        "text/plain; charset=utf-8",
        TOKEN,
    )


CHECKS = [
    {"bucket": BUCKET, "measurement": "power", "tag_key": "id", "expected_values": ["site-c"]},
    {"bucket": BUCKET, "measurement": "power", "item_prefix": "all"},
    {"bucket": BUCKET, "measurement": "energy", "tag_key": "id", "item_prefix": "energy"},
    {"bucket": BUCKET, "measurement": ODD_MEASUREMENT, "tag_key": ODD_TAG, "item_prefix": "odd"},
    {"bucket": 'no"such${bucket}', "measurement": "power"},
]


def verify(name: str, lines: list[str], now: int) -> None:
    assert lines[0] == "<<<influxdb2_freshness:sep(0)>>>", lines
    records = [json.loads(line) for line in lines[1:]]
    items = {r["item"]: r for r in records if "item" in r}
    print(f"{name}: {json.dumps(records, indent=1)}")
    assert TOKEN not in "\n".join(lines)

    def age(item: str) -> float:
        rec = items[item]
        assert "error" not in rec, rec
        return rec["now"] - rec["last_timestamp"]

    assert abs(age(f"{BUCKET} site-a") - (time.time() - now + 600)) < 120
    assert abs(age(f"{BUCKET} site-b") - (time.time() - now + 7200)) < 120
    assert items[f"{BUCKET} site-c"]["last_timestamp"] is None
    assert abs(age("all power") - (time.time() - now + 60)) < 120
    assert abs(age("energy site-a") - (time.time() - now + 3 * 86400)) < 120
    assert abs(age("odd v1") - (time.time() - now + 120)) < 120
    missing = items['no"such${bucket} power']
    assert missing["error_kind"] == "query" and "could not find bucket" in missing["error"], missing
    assert set(items) == {
        f"{BUCKET} site-a",
        f"{BUCKET} site-b",
        f"{BUCKET} site-c",
        "all power",
        "energy site-a",
        "odd v1",
        'no"such${bucket} power',
    }, set(items)


def main() -> int:
    url = sys.argv[1].rstrip("/")
    wait_ready(url)
    now = int(time.time())
    seed(url, now)

    out = subprocess.run(
        [
            sys.executable,
            str(SPECIAL_AGENT),
            "--url",
            url,
            "--org",
            ORG,
            "--token",
            TOKEN,
            *[a for c in CHECKS for a in ("--check", json.dumps(c))],
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    verify("special agent", out, now)

    with tempfile.TemporaryDirectory() as tmp:
        token_file = pathlib.Path(tmp, "token")
        token_file.write_text(TOKEN)
        token_file.chmod(0o600)
        cfg = {"url": url, "org": ORG, "token_file": str(token_file), "checks": CHECKS}
        cfg_file = pathlib.Path(tmp, "influxdb2_freshness.json")
        cfg_file.write_text(json.dumps(cfg))
        cfg_file.chmod(0o600)  # the plugin refuses a config others can write
        out = subprocess.run(
            [os.environ.get("PLUGIN_PYTHON", sys.executable), str(AGENT_PLUGIN)],
            env={**os.environ, "MK_CONFDIR": tmp},
            capture_output=True,
            text=True,
            check=True,
        ).stdout.splitlines()
    verify("agent plugin", out, now)
    print("OK: both collectors match a real InfluxDB 2.x")
    return 0


if __name__ == "__main__":
    sys.exit(main())
