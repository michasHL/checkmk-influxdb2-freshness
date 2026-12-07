# Copyright (C) 2026 Michael Kranz <michasHL> - License: GNU General Public License v2
"""Tests for the special agent CLI, password store lookup and server_side_calls."""

from __future__ import annotations

import ast
import json
import re
import sys
import types

import pytest
from cmk.server_side_calls.v1 import HostConfig, IPv4Config, IPv6Config, Secret
from conftest import PLUGINS
from influxdb2_freshness.server_side_calls.special_agent import special_agent_influxdb2_freshness
from influxdb2_freshness.special_agent import agent_influxdb2_freshness as agent
from mock_influxdb import MockInfluxDB

TOKEN = "s3cret-token"
DATA = {"power": [["site-a", "2026-01-01T10:00:00Z"]]}


def _run(capsys, argv: list[str]) -> list[dict]:
    assert agent.main(argv) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "<<<influxdb2_freshness:sep(0)>>>"
    return [json.loads(line) for line in lines[1:]]


def test_token_or_token_id_is_required() -> None:
    with pytest.raises(SystemExit):
        agent.parse_args(["--url", "http://x", "--org", "o", "--check", "{}"])
    with pytest.raises(SystemExit):
        agent.parse_args(
            [
                "--url",
                "http://x",
                "--org",
                "o",
                "--token",
                "a",
                "--token-id",
                "b:c",
                "--check",
                "{}",
            ]
        )


def test_run_with_password_store_reference(monkeypatch, capsys) -> None:
    seen = []

    def fake_resolve(reference: str) -> str:
        seen.append(reference)
        return TOKEN

    monkeypatch.setattr(agent, "resolve_token_reference", fake_resolve)
    check = json.dumps({"bucket": "b", "measurement": "power", "tag_key": "site"})
    with MockInfluxDB(TOKEN, "demo", DATA) as mock:
        records = _run(
            capsys,
            ["--url", mock.url, "--org", "demo", "--token-id", "pw:/store", "--check", check],
        )
    assert seen == ["pw:/store"]
    (series,) = [r for r in records if "item" in r]
    assert series["item"] == "b site-a"
    assert series["last_time_iso"] == "2026-01-01T10:00:00Z"
    assert [r["scope"] for r in records if "scope" in r] == ["b"]


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        (["--lookback", "7d"], "Invalid lookback"),
        (["--timeout", "0"], "Timeout must be"),
        (["--url", "file:///etc/passwd"], "Invalid InfluxDB URL"),
        (["--org", " "], "organization is empty"),
        (["--token", ""], "token is empty"),
    ],
)
def test_bad_arguments_become_config_errors(capsys, extra: list[str], message: str) -> None:
    argv = ["--url", "http://127.0.0.1:9", "--org", "o", "--token", "t", "--check", "{}"]
    for flag, value in zip(extra[::2], extra[1::2], strict=True):
        if flag in argv:
            argv[argv.index(flag) + 1] = value
        else:
            argv += [flag, value]
    records = _run(capsys, argv)
    assert len(records) == 1
    assert records[0]["scope"] == "" and message in records[0]["error"]


def test_invalid_check_json_is_reported(capsys) -> None:
    argv = ["--url", "http://127.0.0.1:9", "--org", "o", "--token", "t", "--check", "{oops"]
    records = _run(capsys, argv)
    assert "Invalid --check JSON" in records[0]["error"]


@pytest.fixture
def fake_cmk_modules(monkeypatch):
    def install(v1_unstable: types.ModuleType | None, utils_store: types.ModuleType | None):
        monkeypatch.setitem(sys.modules, "cmk.password_store", types.ModuleType("x"))
        monkeypatch.setitem(sys.modules, "cmk.password_store.v1_unstable", v1_unstable)
        monkeypatch.setitem(sys.modules, "cmk.utils", types.ModuleType("cmk.utils"))
        monkeypatch.setitem(sys.modules, "cmk.utils.password_store", utils_store)
        if utils_store is not None:
            sys.modules["cmk.utils"].password_store = utils_store  # type: ignore[attr-defined]

    return install


def test_resolve_token_prefers_public_2_5_api(fake_cmk_modules) -> None:
    v1 = types.ModuleType("v1_unstable")
    v1.dereference_secret = lambda raw: types.SimpleNamespace(reveal=lambda: f"tok<{raw}>")
    fake_cmk_modules(v1, None)
    assert agent.resolve_token_reference("pw:/a:b") == "tok<pw:/a:b>"


def test_resolve_token_falls_back_to_2_4_store(fake_cmk_modules) -> None:
    store = types.ModuleType("password_store")
    store.lookup = lambda path, name: f"tok<{name}|{path}>"
    fake_cmk_modules(None, store)
    assert agent.resolve_token_reference("pw:/a:b") == "tok<pw|/a:b>"


def test_resolve_token_errors_are_config_errors(fake_cmk_modules) -> None:
    store = types.ModuleType("password_store")

    def lookup(path, name):
        raise ValueError(f"Password '{name}' not found")

    store.lookup = lookup
    fake_cmk_modules(None, store)
    with pytest.raises(agent.ConfigError, match="not found"):
        agent.resolve_token_reference("pw:/store")
    with pytest.raises(agent.ConfigError, match="<id>:<password store file>"):
        agent.resolve_token_reference("no-colon")


def test_server_side_call_passes_secret_not_plaintext() -> None:
    secret = Secret(7)
    params = {
        "protocol": "https",
        "port": 8443,
        "org": "demo",
        "token": secret,
        "lookback": "-2d",
        "no_cert_check": True,
        "checks": [
            {"bucket": "b", "measurement": "m", "tag_key": "t", "expected_values": ["x"]},
            {"bucket": "b", "measurement": "n", "item_prefix": "p"},
        ],
    }
    host = HostConfig(name="influx", primary_ip_config=IPv4Config(address="192.0.2.10"))
    (command,) = special_agent_influxdb2_freshness(params, host)
    args = command.command_arguments
    assert args[args.index("--token-id") + 1] is secret
    assert "--token" not in args
    assert args[args.index("--url") + 1] == "https://192.0.2.10:8443"
    assert "--no-cert-check" in args
    checks = [json.loads(args[i + 1]) for i, a in enumerate(args) if a == "--check"]
    assert checks == [
        {"bucket": "b", "measurement": "m", "tag_key": "t", "expected_values": ["x"]},
        {"bucket": "b", "measurement": "n", "item_prefix": "p"},
    ]


def test_server_side_call_url_override() -> None:
    params = {
        "org": "o",
        "token": Secret(1),
        "url_override": "https://influx.example.com",
        "checks": [{"bucket": "b", "measurement": "m"}],
    }
    host = HostConfig(name="h", primary_ip_config=IPv4Config(address="192.0.2.1"))
    (command,) = special_agent_influxdb2_freshness(params, host)
    args = command.command_arguments
    assert args[args.index("--url") + 1] == "https://influx.example.com"


@pytest.mark.parametrize(("lookback", "org"), [(None, "o"), ("-7d", "-ops"), ("-1h30m", "o")])
def test_server_side_call_arguments_parse_in_the_agent(lookback: str | None, org: str) -> None:
    params = {
        "org": org,
        "token": Secret(3),
        "checks": [{"bucket": "b", "measurement": "m"}],
        **({"lookback": lookback} if lookback else {}),
    }
    host = HostConfig(name="h", primary_ip_config=IPv4Config(address="192.0.2.1"))
    (command,) = special_agent_influxdb2_freshness(params, host)
    argv = ["3:/store" if isinstance(a, Secret) else a for a in command.command_arguments]
    args = agent.parse_args(argv)
    assert args.lookback == (lookback or "-7d")
    assert args.org == org
    assert args.token_id == "3:/store"


def test_server_side_call_brackets_ipv6_addresses() -> None:
    params = {"org": "o", "token": Secret(1), "checks": [{"bucket": "b", "measurement": "m"}]}
    host = HostConfig(name="h", primary_ip_config=IPv6Config(address="2001:db8::10"))
    (command,) = special_agent_influxdb2_freshness(params, host)
    args = command.command_arguments
    assert args[args.index("--url") + 1] == "http://[2001:db8::10]:8086"
    agent.validate_url(args[args.index("--url") + 1])


def test_lookback_regex_matches_agent_validation() -> None:
    # The ruleset needs cmk.rulesets, so read the constant from the source instead.
    source = (PLUGINS / "influxdb2_freshness" / "rulesets" / "special_agent.py").read_text()
    (node,) = [
        n
        for n in ast.parse(source).body
        if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "LOOKBACK_REGEX"
    ]
    regex = ast.literal_eval(node.value)

    for value in ["-7d", "-1h30m", "-1mo", "7d", "-7", "now()", "-7d)"]:
        try:
            agent.validate_lookback(value)
            valid = True
        except agent.ConfigError:
            valid = False
        assert bool(re.match(regex, value)) is valid, value
