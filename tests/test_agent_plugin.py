# Copyright (C) 2026 Michael Kranz <michasHL> - License: GNU General Public License v2
"""Tests for the standalone agent plugin mk_influxdb2_freshness."""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest
from conftest import AGENT_PLUGIN, load_agent_plugin
from mock_influxdb import MockInfluxDB

TOKEN = "plugin-token"
DATA = {"power": [["site-a", "2026-01-01T10:00:00Z"], ["site-b", "2026-01-01T11:00:00Z"]]}
CHECKS = [{"bucket": "b", "measurement": "power", "tag_key": "id", "expected_values": ["site-c"]}]


@pytest.fixture
def plugin():
    return load_agent_plugin()


def _secret(path, text: str, mode: int = 0o600):
    path.write_text(text, encoding="utf-8")
    path.chmod(mode)
    return path


def test_cli_profile_decodes_toml_strings(tmp_path, plugin) -> None:
    configs = _secret(
        tmp_path / "configs",
        "[default]\n"
        '  url = "http://127.0.0.1:8086"\n'
        '  token = "tok\\\\en"\n'
        '  org = "a\\"b \\u00e4"\n'
        "  active = true\n"
        "[other]\n"
        "  org = 'lit\\eral'\n",
    )
    profile = plugin.parse_influx_cli_configs(configs)
    assert (profile["token"], profile["org"]) == ("tok\\en", 'a"b \u00e4')
    assert plugin._toml_string("'lit\\eral'") == "lit\\eral"


def _run_plugin(conf_dir) -> list[dict]:
    env = {**os.environ, "MK_CONFDIR": str(conf_dir)}
    out = subprocess.run(
        [sys.executable, str(AGENT_PLUGIN)], env=env, capture_output=True, text=True, check=True
    ).stdout.splitlines()
    if not out:
        return []
    assert out[0] == "<<<influxdb2_freshness:sep(0)>>>"
    return [json.loads(line) for line in out[1:]]


def test_no_config_means_no_output(tmp_path) -> None:
    assert _run_plugin(tmp_path) == []


def test_end_to_end_with_token_file(tmp_path) -> None:
    token_file = _secret(tmp_path / "token", TOKEN + "\n")
    with MockInfluxDB(TOKEN, "demo", DATA) as mock:
        cfg = {"url": mock.url, "org": "demo", "token_file": str(token_file), "checks": CHECKS}
        _secret(tmp_path / "influxdb2_freshness.json", json.dumps(cfg), 0o644)
        records = _run_plugin(tmp_path)
    items = {r["item"]: r for r in records if "item" in r}
    assert set(items) == {"b site-a", "b site-b", "b site-c"}
    assert items["b site-c"]["last_timestamp"] is None
    assert TOKEN not in json.dumps(records)


def test_influx_cli_profile_fallback(tmp_path, plugin) -> None:
    configs = _secret(
        tmp_path / "configs",
        '[default]\n  url = "http://192.0.2.1:8086"\n  token = "old"\n  org = "o1"\n'
        '[main]\n  url = "http://127.0.0.1:1"\n  token = "cli-token"\n  org = "demo"\n'
        "  active = true\n",
    )
    seen = {}

    def fake_collect(**kwargs):
        seen.update(kwargs)
        return []

    plugin.collect = fake_collect
    cfg = {"influx_configs_path": str(configs), "checks": CHECKS}
    plugin.records_from_config(cfg, tmp_path / "cfg.json")
    assert (seen["url"], seen["org"], seen["token"]) == ("http://127.0.0.1:1", "demo", "cli-token")


@pytest.mark.parametrize(
    ("cfg", "message"),
    [
        ([], "must be a JSON object"),
        ({"org": "o", "token_file": "/nonexistent/token"}, "Cannot read token_file"),
        ({"org": "o"}, "No API token"),
        ({"token_file": "TOKEN"}, "No organization"),
        ({"org": "o", "token_file": "TOKEN", "lookback": "1d"}, "Invalid lookback"),
        ({"org": "o", "token_file": "TOKEN", "timeout_seconds": 0}, "Timeout must be"),
        ({"org": "o", "token_file": "TOKEN", "verify_ssl": "no"}, "verify_ssl"),
        ({"org": "o", "token_file": "TOKEN", "checks": {"a": 1}}, "'checks' must be a list"),
        ({"org": "o", "token_file": "TOKEN", "url": "ftp://x"}, "Invalid InfluxDB URL"),
        ({"org": "o", "token_file": "TOKEN"}, "No checks configured"),
        (
            {"org": "o", "token_file": "TOKEN", "url": "https://x", "ca_bundle": "/nonexistent"},
            "Cannot load CA bundle",
        ),
    ],
)
def test_config_problems_are_reported(tmp_path, plugin, cfg, message: str) -> None:
    token_file = _secret(tmp_path / "token", "t")
    if isinstance(cfg, dict):
        cfg = {"influx_configs_path": str(tmp_path / "none"), **cfg}
        if cfg.get("token_file") == "TOKEN":
            cfg["token_file"] = str(token_file)
    records = plugin.records_from_config(cfg, tmp_path / "cfg.json")
    assert len(records) == 1
    assert records[0]["scope"] == "" and records[0]["error_kind"] == "config"
    assert message in records[0]["error"]


def test_world_readable_token_files_are_refused(tmp_path, plugin) -> None:
    token_file = _secret(tmp_path / "token", "t", 0o644)
    cfg = {
        "org": "o",
        "token_file": str(token_file),
        "checks": CHECKS,
        "influx_configs_path": str(tmp_path / "none"),
    }
    records = plugin.records_from_config(cfg, tmp_path / "cfg.json")
    assert "world-readable" in records[0]["error"]

    cfg_path = _secret(tmp_path / "cfg.json", "{}", 0o644)
    cfg = {
        "org": "o",
        "token": "inline",
        "checks": CHECKS,
        "influx_configs_path": str(tmp_path / "none"),
    }
    records = plugin.records_from_config(cfg, cfg_path, cfg_path.stat().st_mode)
    assert "world-readable" in records[0]["error"]


@pytest.mark.parametrize("mode", [0o664, 0o646])
def test_config_writable_by_others_is_refused(tmp_path, mode: int) -> None:
    cfg = {"org": "o", "token_file": "/nonexistent", "checks": CHECKS}
    _secret(tmp_path / "influxdb2_freshness.json", json.dumps(cfg), mode)
    records = _run_plugin(tmp_path)
    assert len(records) == 1 and "writable by group or others" in records[0]["error"]


def test_cli_profile_writable_by_others_is_refused(tmp_path, plugin) -> None:
    configs = _secret(tmp_path / "configs", '[a]\n  token = "x"\n', 0o620)
    records = plugin.records_from_config(
        {"org": "o", "influx_configs_path": str(configs), "checks": CHECKS}, tmp_path / "c"
    )
    assert "writable by group or others" in records[0]["error"]


def test_cli_profile_token_stays_with_its_server(tmp_path, plugin) -> None:
    configs = _secret(
        tmp_path / "configs",
        '[main]\n  url = "https://first.example"\n  token = "cli-token"\n  org = "o"\n',
    )
    plugin.collect = lambda **kwargs: [kwargs]
    base = {"influx_configs_path": str(configs), "checks": CHECKS}
    for url in ("https://second.example", "http://first.example", "https://first.example:8086"):
        records = plugin.records_from_config({**base, "url": url}, tmp_path / "c")
        assert "remove 'url' to use the profile's server" in records[0]["error"], url
        assert "cli-token" not in json.dumps(records)
    for url, message in (
        ("https://user:pw@first.example", "must not contain credentials"),
        ("http://[::1", "cannot parse it"),
        ("http://first.example:99999", "cannot parse it"),
    ):
        records = plugin.records_from_config({**base, "url": url}, tmp_path / "c")
        assert message in records[0]["error"] and "pw" not in records[0]["error"], url
    for url in ("https://FIRST.example:443/", "https://first.example"):
        (call,) = plugin.records_from_config({**base, "url": url}, tmp_path / "c")
        assert call["token"] == "cli-token"


def test_cli_profile_token_needs_the_exact_loopback_name(tmp_path, plugin) -> None:
    configs = _secret(
        tmp_path / "configs",
        '[main]\n  url = "http://127.0.0.1:8086"\n  token = "cli-token"\n  org = "o"\n',
    )
    plugin.collect = lambda **kwargs: [kwargs]
    base = {"influx_configs_path": str(configs), "checks": CHECKS}
    for url in ("http://localhost:8086", "http://[::1]:8086"):
        records = plugin.records_from_config({**base, "url": url}, tmp_path / "c")
        assert "cli-token" not in json.dumps(records), url
    (call,) = plugin.records_from_config(base, tmp_path / "c")
    assert (call["url"], call["token"]) == ("http://127.0.0.1:8086", "cli-token")


def test_server_keeps_zone_case_port_zero_and_base_path(plugin) -> None:
    assert plugin._server("http://[fe80::1%lanA]:8086") != plugin._server(
        "http://[fe80::1%lana]:8086"
    )
    assert plugin._server("http://[fe80::1%lanA]:8086") == ("http", "fe80::1%lanA", 8086, "")
    assert plugin._server("http://x:0") != plugin._server("http://x")
    assert plugin._server("HTTP://X") == ("http", "x", 80, "")
    assert plugin._server("https://influx%2Eexample") == plugin._server(
        "https://influx%2Eexample:443"
    )
    assert plugin._server("https://gw/tenant-a") != plugin._server("https://gw/tenant-b")
    assert plugin._server("https://gw/tenant-a/") == plugin._server("https://gw/tenant-a")
    assert plugin._server("https://gw/") == plugin._server("https://gw")


def test_fifo_config_is_refused_without_hanging(tmp_path) -> None:
    os.mkfifo(tmp_path / "influxdb2_freshness.json", 0o600)
    env = {**os.environ, "MK_CONFDIR": str(tmp_path)}
    out = subprocess.run(
        [sys.executable, str(AGENT_PLUGIN)], env=env, capture_output=True, text=True, timeout=10
    ).stdout
    assert "is not a regular file" in out


def test_invalid_json_config(tmp_path) -> None:
    _secret(tmp_path / "influxdb2_freshness.json", "{oops")
    records = _run_plugin(tmp_path)
    assert records[0]["scope"] == "" and "Cannot load" in records[0]["error"]


def test_unreadable_cli_profile_is_only_an_error_when_needed(tmp_path, plugin) -> None:
    locked = tmp_path / "locked"
    locked.mkdir()
    configs = _secret(locked / "configs", '[a]\n  token = "x"\n')
    locked.chmod(0o000)
    try:
        if os.access(configs, os.R_OK):
            pytest.skip("running as root")
        token_file = _secret(tmp_path / "token", "t")
        base = {"influx_configs_path": str(configs), "checks": CHECKS}
        complete = {**base, "url": "http://127.0.0.1:9", "org": "o", "token_file": str(token_file)}
        records = plugin.records_from_config(complete, tmp_path / "cfg.json")
        assert "influx CLI" not in json.dumps(records)
        records = plugin.records_from_config({**base, "org": "o"}, tmp_path / "cfg.json")
        assert "Cannot read influx CLI configs" in records[0]["error"]
    finally:
        locked.chmod(0o700)
