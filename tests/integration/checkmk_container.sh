#!/bin/bash
# Copyright (C) 2026 Michael Kranz <michasHL> - License: GNU General Public License v2
# Runs inside a checkmk/check-mk-* container (see .github/workflows/ci-release.yml)
# with the repository mounted read-only at /work and the built MKP in /work/dist.
set -euo pipefail

omd create --no-tmpfs --no-autostart ci >/dev/null
PKG_NAME="$(python3 -c 'import json; print(json.load(open("/work/manifest.json"))["name"])')"
PKG_VER="$(python3 -c 'import json; print(json.load(open("/work/manifest.json"))["version"])')"
MKP_FILE="/work/dist/${PKG_NAME}-${PKG_VER}.mkp"
su - ci -c "mkp inspect '${MKP_FILE}' && mkp add '${MKP_FILE}' && mkp enable '${PKG_NAME}' '${PKG_VER}'"

su - ci -c "python3 - '${PKG_NAME}'" <<'PY'
# Import every plugin module with the real Checkmk APIs and build the forms.
import importlib
import pathlib
import sys

pkg = sys.argv[1]
root = pathlib.Path.home() / "local/lib/python3"
imported = []
for py in sorted((root / "cmk_addons/plugins" / pkg).rglob("*.py")):
    if py.name == "__init__.py":
        continue
    module = importlib.import_module(".".join(py.relative_to(root).with_suffix("").parts))
    imported.append(module.__name__)
    for name, obj in vars(module).items():
        if name.startswith("rule_spec_"):
            obj.parameter_form()
            print(f"Built form of {module.__name__}.{name}")
print(f"Imported {len(imported)} modules: {imported}")
PY

su - ci -c "python3 -" <<'PY'
# Store a token in the real password store, build the command with the real
# server_side_calls API and run the installed special agent with it against the
# mock InfluxDB (which checks the token).
import json
import pathlib
import subprocess
import sys

sys.path.insert(0, "/work/tests")
from mock_influxdb import MockInfluxDB

from cmk.server_side_calls.v1 import HostConfig, IPv4Config, Secret
from cmk.utils import password_store
from cmk_addons.plugins.influxdb2_freshness.server_side_calls.special_agent import (
    special_agent_influxdb2_freshness,
)

token = "token-from-password-store"
store = pathlib.Path.home() / "tmp/ci_password_store"
password_store.save({"influx_ci": token}, store)

agent = (
    pathlib.Path.home()
    / "local/lib/python3/cmk_addons/plugins/influxdb2_freshness/libexec/agent_influxdb2_freshness"
)
data = {"power": [["site-a", "2026-01-01T10:00:00Z"]]}
with MockInfluxDB(token, "demo", data) as mock:
    params = {
        "protocol": "http",
        "port": int(mock.url.rsplit(":", 1)[1]),
        "org": "demo",
        "token": Secret(1),
        "checks": [{"bucket": "b", "measurement": "power", "tag_key": "id"}],
    }
    host = HostConfig(name="ci", ipv4_config=IPv4Config(address="127.0.0.1"))
    (command,) = special_agent_influxdb2_freshness(params, host)
    argv = [str(agent)] + [
        f"influx_ci:{store}" if isinstance(arg, Secret) else arg
        for arg in command.command_arguments
    ]
    out = subprocess.run(argv, capture_output=True, text=True, check=True).stdout
print(out)
records = [json.loads(line) for line in out.splitlines()[1:]]
series = [r for r in records if r.get("item") == "b site-a"]
assert series and "error" not in series[0], records
assert series[0]["last_time_iso"] == "2026-01-01T10:00:00Z", records
assert series[0]["lookback"] == "-7d", records
assert token not in out
print("Password store round trip OK")
PY
