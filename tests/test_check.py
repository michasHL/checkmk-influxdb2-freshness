# Copyright (C) 2026 Michael Kranz <michasHL> - License: GNU General Public License v2
"""Tests for the influxdb2_freshness agent section and check plugin."""

from __future__ import annotations

import json

from cmk.agent_based.v2 import Metric, Result, State
from influxdb2_freshness.agent_based import influxdb2_freshness as check

NOW = 100000.0


def _section(*records: dict):
    return check.parse_influxdb2_freshness([[json.dumps(r)] for r in records])


def _series(item: str, **kw) -> dict:
    return {"item": item, "measurement": "power", "now": NOW, "lookback": "-7d", **kw}


def _states(results) -> list[State]:
    return [r.state for r in results if isinstance(r, Result)]


def _run(item: str, section, params=None) -> list:
    return list(check.check_influxdb2_freshness(item, params or check.DEFAULT_PARAMS, section))


check.DEFAULT_PARAMS = {"data_age": check.DEFAULT_LEVELS}


def test_fresh_stale_and_missing_series() -> None:
    section = _section(
        _series("b a", last_timestamp=NOW - 600, last_time_iso="2026-01-01T00:00:00Z"),
        _series("b b", last_timestamp=None),
        _series("b old", last_timestamp=NOW - 30000),
    )
    assert [s.item for s in check.discover_influxdb2_freshness(section)] == ["b a", "b b", "b old"]

    fresh = _run("b a", section)
    assert _states(fresh) == [State.OK, State.OK]
    assert Metric("influxdb2_data_age", 600.0) in fresh
    assert "2026-01-01T00:00:00Z" in fresh[-1].summary

    assert State.WARN in _states(_run("b a", section, {"data_age": ("fixed", (300.0, 900.0))}))
    assert _states(_run("b b", section)) == [State.CRIT]
    assert _states(_run("b old", section))[0] == State.CRIT


def test_future_timestamps_count_as_zero_age() -> None:
    section = _section(_series("b a", last_timestamp=NOW + 50))
    assert Metric("influxdb2_data_age", 0.0) in _run("b a", section)


def test_query_errors_are_crit_and_config_errors_unknown() -> None:
    section = _section(
        _series("b q", error="InfluxDB query failed: HTTP 401", error_kind="query"),
        _series("b c", error="collision", error_kind="config"),
    )
    assert _states(_run("b q", section)) == [State.CRIT]
    assert _states(_run("b c", section)) == [State.UNKNOWN]


def test_records_from_agent_plugin_1_0_0_stay_compatible() -> None:
    old = {
        "item": "b a",
        "bucket": "b",
        "measurement": "power",
        "tag_key": "id",
        "tag_value": "a",
        "now": NOW,
        "lookback": "-7d",
        "error": "InfluxDB query failed: x",
    }
    assert _states(_run("b a", _section(old))) == [State.CRIT]


def test_vanished_tag_value_is_crit_via_scope() -> None:
    section = _section(
        {"scope": "b", "tag_key": "site", "lookback": "-3d"}, _series("b a", last_timestamp=NOW)
    )
    results = _run("b gone", section)
    assert _states(results) == [State.CRIT]
    assert "-3d" in results[0].summary
    # Items of another prefix are left to Checkmk's "item not found" handling.
    assert _run("other x", section) == []


def test_scope_error_applies_to_discovered_items() -> None:
    section = _section(
        {"scope": "b", "tag_key": "site", "error": "HTTP 401", "error_kind": "query"}
    )
    assert _states(_run("b a", section)) == [State.CRIT]
    section = _section({"scope": "", "error": "No API token", "error_kind": "config"})
    assert _states(_run("anything", section)) == [State.UNKNOWN]


def test_global_error_does_not_hide_a_vanished_tag_value() -> None:
    section = _section(
        {"scope": "", "error": "Invalid check b/x", "error_kind": "config"},
        {"scope": "b", "tag_key": "site", "lookback": "-3d", "observed": 1},
    )
    results = _run("b gone", section)
    assert _states(results) == [State.CRIT]
    assert "No data" in results[0].summary
    # Without a tag check for the prefix, the global error still applies.
    assert _states(_run("c gone", section)) == [State.UNKNOWN]


def test_failed_measurement_check_reaches_only_the_collector() -> None:
    section = _section(
        {"scope": "b", "measurement": "power", "tag_key": "", "error": "HTTP 401"},
    )
    assert _run("b other", section) == []
    results = _collector(section)
    assert _states(results) == [State.CRIT, State.OK]
    assert results[0].summary == "b power: HTTP 401"


def _collector(section) -> list:
    return list(check.check_influxdb2_freshness_collector(section))


def test_global_config_problem_shows_on_collector_not_on_healthy_items() -> None:
    section = _section(
        {"scope": "", "error": "Invalid check b/x", "error_kind": "config"},
        _series("b a", last_timestamp=NOW),
    )
    assert _states(_run("b a", section)) == [State.OK]
    results = _collector(section)
    assert _states(results) == [State.UNKNOWN, State.OK]
    assert results[0].summary == "Invalid check b/x"


def test_collector_reports_failures_without_any_series() -> None:
    section = _section(
        {"scope": "b", "lookback": "-7d", "error": "HTTP 404 bucket not found"},
        {"scope": "c", "lookback": "-7d", "observed": 0},
        _series("c expected", last_timestamp=None),
        {"scope": "d", "lookback": "-7d", "observed": 1},
        {"scope": "d", "lookback": "-7d"},
        _series("d x", last_timestamp=NOW, error="Item is produced twice", error_kind="config"),
    )
    assert list(check.discover_influxdb2_freshness_collector(section)) == [check.Service()]
    results = _collector(section)
    assert _states(results) == [State.CRIT, State.WARN, State.OK]
    assert results[0].summary == "b: HTTP 404 bucket not found"
    assert results[1].summary == "c: no tag values within lookback window (-7d)"
    assert results[2].summary == "2 series, 1 with errors (see their services)"


def test_parser_is_robust_against_garbage() -> None:
    section = check.parse_influxdb2_freshness(
        [
            [],
            [""],
            ["not json"],
            ['["a list"]'],
            [json.dumps({"item": ""})],
            [json.dumps(_series("b s", last_timestamp="soon"))],
            [json.dumps(_series("b n", now="x", last_timestamp=NOW))],
            [json.dumps(_series("b nan", last_timestamp=float("nan")))],
        ]
    )
    assert set(section.series) == {"b s", "b n", "b nan"}
    assert _states(_run("b s", section)) == [State.UNKNOWN]
    assert _states(_run("b n", section)) == [State.UNKNOWN]
    assert _states(_run("b nan", section)) == [State.UNKNOWN]


def test_agent_output_roundtrip() -> None:
    from influxdb2_freshness.special_agent import agent_influxdb2_freshness as agent

    def fake_query(*_a, **_kw):
        return [{"_time": "1970-01-02T03:46:40Z", "id": "x"}]

    records = agent.collect(
        url="http://x",
        org="o",
        token="t",
        checks=[{"bucket": "b", "measurement": "m", "tag_key": "id"}],
        lookback="-7d",
        timeout=5,
        ssl_context=None,
        now=NOW + 60,
        query=fake_query,
    )
    lines = agent.render_section(records)[1:]
    section = check.parse_influxdb2_freshness([[line] for line in lines])
    assert Metric("influxdb2_data_age", 60.0) in _run("b x", section)
