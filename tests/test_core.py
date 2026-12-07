# Copyright (C) 2026 Michael Kranz <michasHL> - License: GNU General Public License v2
"""Tests for the query/collect core shared by the special agent and the agent plugin."""

from __future__ import annotations

import json
import types

import pytest
from conftest import AGENT_PLUGIN, SPECIAL_AGENT, load_agent_plugin
from influxdb2_freshness.special_agent import agent_influxdb2_freshness as special_agent
from mock_influxdb import MockInfluxDB

TOKEN = "test-token-123"
DATA = {
    "power": [
        ["site-a", "2026-01-01T10:00:00Z"],
        ["site-a", "2026-01-01T11:00:00.123456789Z"],
        ["site-b", "2026-01-01T09:00:00Z"],
        [None, "2026-01-01T12:00:00Z"],
    ],
    "energy": [["site-a", "2026-01-01T08:00:00Z"]],
}


def _block(path) -> str:
    text = path.read_text(encoding="utf-8")
    return text[text.index("# --- BEGIN SHARED CORE") : text.index("# --- END SHARED CORE")]


@pytest.fixture(params=["special_agent", "agent_plugin"])
def core(request) -> types.ModuleType:
    return special_agent if request.param == "special_agent" else load_agent_plugin()


def test_shared_core_is_identical_in_both_collectors() -> None:
    assert _block(SPECIAL_AGENT) == _block(AGENT_PLUGIN)


@pytest.mark.parametrize(
    ("raw", "flux"),
    [
        ("plain", '"plain"'),
        ('a"b', r'"a\"b"'),
        ("back\\slash", r'"back\\slash"'),
        ("x${y}", r'"x\${y}"'),
        ("$5", '"$5"'),
        ("line\nbreak\ttab\r", r'"line\nbreak\ttab\r"'),
        ('") |> drop() //', r'"\") |> drop() //"'),
    ],
)
def test_flux_string_escapes(core, raw: str, flux: str) -> None:
    assert core.flux_string(raw) == flux


def test_build_flux_query_quotes_every_user_value(core) -> None:
    flux = core.build_flux_query('b"x', 'm"y', 't"z', "-7d")
    assert 'from(bucket: "b\\"x")' in flux
    assert 'r._measurement == "m\\"y"' in flux
    assert 'group(columns: ["t\\"z"])' in flux
    assert 'keep(columns: ["_time", "t\\"z"])' in flux
    assert "|> last()" in flux

    no_tag = core.build_flux_query("b", "m", "", "-24h")
    assert "|> group()\n" in no_tag
    assert 'keep(columns: ["_time"])' in no_tag


@pytest.mark.parametrize("lookback", ["-7d", "-24h", "-1h30m", "-1mo", "-500ms", "-2w", "-10µs"])
def test_valid_lookbacks(core, lookback: str) -> None:
    assert core.validate_lookback(lookback) == lookback


@pytest.mark.parametrize(
    "lookback", ["7d", "-7", "-d", "now()", "-7d)\n|> drop()", "-7d ", "", None, -7, "2026-01-01"]
)
def test_invalid_lookbacks_are_rejected(core, lookback) -> None:
    with pytest.raises(core.ConfigError):
        core.validate_lookback(lookback)
    with pytest.raises(core.ConfigError):
        core.build_flux_query("b", "m", "", lookback)


@pytest.mark.parametrize(
    "url", ["", "ftp://example.com", "file:///etc/passwd", "http://", "https://u:p@example.com"]
)
def test_invalid_urls_are_rejected(core, url: str) -> None:
    with pytest.raises(core.ConfigError):
        core.validate_url(url)


@pytest.mark.parametrize("timeout", [0, 121, "abc", None])
def test_invalid_timeouts_are_rejected(core, timeout) -> None:
    with pytest.raises(core.ConfigError):
        core.validate_timeout(timeout)


def test_parse_iso_epoch(core) -> None:
    assert core.parse_iso_epoch("1970-01-01T00:00:10Z") == 10.0
    assert core.parse_iso_epoch("1970-01-01T00:00:10.123456789Z") == pytest.approx(10.123456)
    assert core.parse_iso_epoch("1970-01-01T00:00:10.1234Z") == pytest.approx(10.1234)
    assert core.parse_iso_epoch("1970-01-01T00:00:10.5Z") == pytest.approx(10.5)
    assert core.parse_iso_epoch("1970-01-01T01:00:10+01:00") == 10.0
    assert core.parse_iso_epoch("1970-01-01T00:00:10") is None  # no timezone
    assert core.parse_iso_epoch("not-a-time") is None
    assert core.parse_iso_epoch(None) is None


def test_parse_flux_csv_handles_annotations_and_multiple_tables(core) -> None:
    body = (
        "#datatype,string,long,dateTime:RFC3339,string\r\n"
        "#group,false,false,false,true\r\n"
        "#default,_result,,,\r\n"
        ",result,table,_time,id\r\n"
        ",,0,2026-01-01T00:00:00Z,a\r\n"
        "\r\n"
        ",result,table,_time,id\r\n"
        ",,1,2026-01-02T00:00:00Z,b\r\n"
    )
    rows = core.parse_flux_csv(body)
    assert [(r["id"], r["_time"]) for r in rows] == [
        ("a", "2026-01-01T00:00:00Z"),
        ("b", "2026-01-02T00:00:00Z"),
    ]


def test_parse_flux_csv_raises_on_error_table(core) -> None:
    body = ',error,reference\r\n,"bucket ""x"" not found",\r\n'
    with pytest.raises(core.FreshnessError, match='bucket "x" not found'):
        core.parse_flux_csv(body)


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("<html><body>Please log in</body></html>\n", "something other than Flux CSV"),
        (",result,table,_time,x\r\n,,0,2026-01-01T00:00:00Z," + "a" * 200_000, "Malformed"),
    ],
)
def test_parse_flux_csv_rejects_non_flux_responses(core, body: str, message: str) -> None:
    with pytest.raises(core.FreshnessError, match=message):
        core.parse_flux_csv(body)


def test_parse_flux_csv_raises_on_malformed_rows(core) -> None:
    with pytest.raises(core.FreshnessError):
        core.parse_flux_csv(",result,table,_time\r\n,,0\r\n")


def _collect(core, url: str, checks: list, token: str = TOKEN, **kw):
    return core.collect(
        url=url,
        org="demo",
        token=token,
        checks=checks,
        lookback="-7d",
        timeout=5,
        ssl_context=None,
        now=1767268800.0,  # 2026-01-01T12:00:00Z
        **kw,
    )


def test_collect_against_mock_influxdb(core) -> None:
    checks = [
        {"bucket": "b", "measurement": "power", "tag_key": "site", "expected_values": ["site-c"]},
        {"bucket": "b", "measurement": "energy"},
        {"bucket": "b", "measurement": "missing"},
    ]
    with MockInfluxDB(TOKEN, "demo", DATA) as mock:
        records = _collect(core, mock.url, checks)
        assert mock.requests[0]["headers"]["Authorization"] == f"Token {TOKEN}"

    by_item = {r["item"]: r for r in records if "item" in r}
    assert list(by_item) == ["b site-c", "b site-a", "b site-b", "b energy", "b missing"]
    assert by_item["b site-a"]["last_timestamp"] == pytest.approx(1767265200.123456)
    assert by_item["b site-c"]["last_timestamp"] is None
    assert by_item["b missing"]["last_timestamp"] is None
    assert "error" not in by_item["b energy"]
    assert {"scope": "b", "bucket": "b", "measurement": "power", "tag_key": "site"}.items() <= [
        r for r in records if "scope" in r
    ][0].items()
    assert all(TOKEN not in json.dumps(r) for r in records)


def test_collect_reports_auth_failure_for_every_known_item(core) -> None:
    checks = [
        {"bucket": "b", "measurement": "power", "tag_key": "site", "expected_values": ["x"]},
        {"bucket": "b", "measurement": "energy"},
    ]
    with MockInfluxDB(TOKEN, "demo", DATA) as mock:
        records = _collect(core, mock.url, checks, token="wrong")
    errors = {r.get("item", "scope:" + r.get("scope", "")): r["error"] for r in records}
    assert set(errors) == {"b x", "scope:b", "b energy"}
    assert all("HTTP 401" in e and "unauthorized access" in e for e in errors.values())
    assert all(r["error_kind"] == "query" for r in records)
    assert all("wrong" not in json.dumps(r) for r in records)


def test_collect_reports_unreachable_server(core) -> None:
    records = _collect(core, "http://127.0.0.1:9", [{"bucket": "b", "measurement": "m"}])
    assert records[0]["item"] == "b m"
    assert records[0]["error"].startswith("InfluxDB query failed")


def test_redirects_are_not_followed(core) -> None:
    with MockInfluxDB(TOKEN, "demo", DATA) as mock:
        records = _collect(core, f"{mock.url}/redirect", [{"bucket": "b", "measurement": "power"}])
        assert len(mock.requests) == 1
    assert "redirect" in records[0]["error"]


def test_item_collisions_become_errors(core) -> None:
    checks = [
        {"bucket": "b", "measurement": "power"},
        {"bucket": "b", "measurement": "power"},
        {"bucket": "b", "measurement": "energy", "tag_key": "site", "item_prefix": "b-energy"},
    ]
    with MockInfluxDB(TOKEN, "demo", DATA) as mock:
        records = _collect(core, mock.url, checks)
    items = [r for r in records if "item" in r]
    collided = [r for r in items if r["item"] == "b power"]
    assert len(collided) == 2
    assert all("item_prefix" in r["error"] and r["error_kind"] == "config" for r in collided)
    assert any(r["item"] == "b-energy site-a" and "error" not in r for r in items)


def test_collision_between_tag_and_measurement_check(core) -> None:
    def fake_query(_url, _org, _token, flux, **_kw):
        if '"site"' in flux:
            return [{"site": "west", "_time": "2020-01-01T00:00:00Z"}]
        return [{"_time": "2026-01-01T00:00:00Z"}]

    checks = [
        {"bucket": "b", "measurement": "m", "tag_key": "site"},
        {"bucket": "b", "measurement": "west"},
    ]
    records = _collect(core, "http://x", checks, query=fake_query)
    west = [r for r in records if r.get("item") == "b west"]
    assert len(west) == 2
    expected = "check 1 (b/m by site = 'west'), check 2 (b/west)"
    assert all(expected in r["error"] for r in west)


@pytest.mark.parametrize(
    ("first", "second", "overlap"),
    [("b", "b", True), ("b", "b west", True), ("b west", "b", True), ("b", "bw", False)],
)
def test_overlapping_tag_check_prefixes_are_config_errors(core, first, second, overlap) -> None:
    queried = []

    def fake_query(_url, _org, _token, flux, **_kw):
        queried.append(flux)
        return [{"site": "west", "_time": "2026-01-01T00:00:00Z"}]

    checks = [
        {"bucket": "b", "measurement": "m", "tag_key": "site", "item_prefix": first},
        {"bucket": "b", "measurement": "n", "tag_key": "region", "item_prefix": second},
        {"bucket": "c", "measurement": "m", "tag_key": "site"},
    ]
    records = _collect(core, "http://x", checks, query=fake_query)
    errors = [r for r in records if r.get("error")]
    if overlap:
        assert [(r["scope"], r["error_kind"]) for r in errors] == [
            (first, "config"),
            (second, "config"),
        ]
        assert "overlaps tag check(s) 2" in errors[0]["error"]
        assert len(queried) == 1
    else:
        assert errors == [] and len(queried) == 3


def test_check_names_are_queried_as_written(core) -> None:
    fluxes = []

    def fake_query(_url, _org, _token, flux, **_kw):
        fluxes.append(flux)
        return [{" site ": "west ", "_time": "2026-01-01T00:00:00Z"}]

    checks = [
        {
            "bucket": " b ",
            "measurement": " power ",
            "tag_key": " site ",
            "expected_values": ["west "],
        }
    ]
    records = _collect(core, "http://x", checks, query=fake_query)
    assert 'from(bucket: " b ")' in fluxes[0]
    assert 'r._measurement == " power "' in fluxes[0]
    items = [r for r in records if "item" in r]
    assert [(r["item"], r["tag_value"]) for r in items] == [("b west", "west ")]
    assert "error" not in items[0]


def test_reference_time_is_taken_after_the_query(core, monkeypatch) -> None:
    clock = [1000.0]
    monkeypatch.setattr(core.time, "time", lambda: clock[0])

    def slow_query(*_args, **_kw):
        clock[0] += 30
        return [{"_time": "1970-01-01T00:10:00Z"}]

    (record,) = core.collect(
        url="http://x",
        org="demo",
        token=TOKEN,
        checks=[{"bucket": "b", "measurement": "m"}],
        lookback="-7d",
        timeout=5,
        ssl_context=None,
        query=slow_query,
    )
    assert record["now"] == 1030.0


def test_unparsable_timestamp_never_shows_the_token(core) -> None:
    def fake_query(*_args, **_kw):
        return [{"_time": f"bad {TOKEN}" + "x" * 100}]

    (record,) = _collect(core, "http://x", [{"bucket": "b", "measurement": "m"}], query=fake_query)
    assert record["last_time_iso"] is None
    assert record["error_kind"] == "query" and "Cannot parse" in record["error"]
    assert TOKEN not in json.dumps(record) and TOKEN[:8] not in json.dumps(record)


def test_failed_measurement_check_adds_a_scope_record(core) -> None:
    def failing(*_args, **_kw):
        raise core.FreshnessError("HTTP 401")

    records = _collect(core, "http://x", [{"bucket": "b", "measurement": "m"}], query=failing)
    assert [r.get("item") for r in records] == ["b m", None]
    assert records[1]["scope"] == "b" and records[1]["error"] == "HTTP 401"


def test_tag_values_that_differ_only_in_spaces_collide_within_one_check(core) -> None:
    def fake_query(*_args, **_kw):
        return [
            {"site": "west", "_time": "2020-01-01T00:00:00Z"},
            {"site": "west ", "_time": "2026-01-01T00:00:00Z"},
        ]

    checks = [{"bucket": "b", "measurement": "m", "tag_key": "site"}]
    west = [r for r in _collect(core, "http://x", checks, query=fake_query) if "item" in r]
    assert [r["item"] for r in west] == ["b west", "b west"]
    assert all("produced more than once" in r["error"] for r in west)


def test_collision_message_is_bounded(core) -> None:
    def fake_query(*_args, **_kw):
        return [{"site": "w" + " " * n, "_time": "2026-01-01T00:00:00Z"} for n in range(50)]

    checks = [{"bucket": "b", "measurement": "m", "tag_key": "site"}]
    records = [r for r in _collect(core, "http://x", checks, query=fake_query) if "item" in r]
    assert len(records) == 50
    assert all(r["error"] == records[0]["error"] for r in records)
    assert "and 47 more" in records[0]["error"] and len(records[0]["error"]) < 400


@pytest.mark.parametrize("secret", ["*", "**", "***", "a*", "ab"])
def test_redact_leaves_no_trace_of_any_token(core, secret: str) -> None:
    text = f"Token {secret} and a{secret}b *** aabb"
    assert secret not in core.redact(text, secret)


@pytest.mark.parametrize("token", [TOKEN, "abc"])
@pytest.mark.parametrize("path", ["echo", "reason", "fluxerror"])
def test_token_is_redacted_from_echoed_errors(core, path: str, token: str) -> None:
    with MockInfluxDB(token, "demo", DATA) as mock:
        records = _collect(
            core, f"{mock.url}/{path}", [{"bucket": "b", "measurement": "power"}], token=token
        )
    error = records[0]["error"]
    assert "Token ***" in error or error.endswith("..."), error
    # No full token and no prefix of it cut off by shortening.
    assert not any(token[:n] in error.split("Token ")[-1] for n in range(2, len(token) + 1))
    assert token not in json.dumps(records)


def test_items_that_differ_only_in_trailing_space_collide(core) -> None:
    def fake_query(*_args, **_kw):
        return [{"site": "west ", "_time": "2026-01-01T00:00:00Z"}]

    checks = [
        {"bucket": "b", "measurement": "power", "tag_key": "site"},
        {"bucket": "b", "measurement": "west"},
    ]
    records = _collect(core, "http://x", checks, query=fake_query)
    west = [r for r in records if "item" in r]
    assert [r["item"] for r in west] == ["b west", "b west"]
    assert all("produced more than once" in r["error"] for r in west)


def test_scope_records_count_observed_tag_values(core) -> None:
    def fake_query(_url, _org, _token, flux, **_kw):
        return [{"site": "a", "_time": "2026-01-01T00:00:00Z"}] if '"power"' in flux else []

    checks = [
        {"bucket": "b", "measurement": "power", "tag_key": "site"},
        {
            "bucket": "b",
            "measurement": "energy",
            "tag_key": "site",
            "expected_values": ["x"],
            "item_prefix": "e",
        },
    ]
    records = _collect(core, "http://x", checks, query=fake_query)
    assert [r["observed"] for r in records if "scope" in r] == [1, 0]


@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("http://[::1", "cannot parse it"),
        ("http://x:99999", "cannot parse it"),
        ("http://user:secretpw@x", "must not contain credentials"),
        ("ftp://user:secretpw@x", "must not contain credentials"),
        ("https:/user:secretpw@x", "must start with http"),
        ("ftp://x/?token=secretpw", "must start with http"),
        ("http://x/a b?token=secretpw", "whitespace or control characters"),
        ("http://x/?token=secretpw", "without '\\?' or '#'"),
        ("http://x/#secretpw", "without '\\?' or '#'"),
    ],
)
def test_bad_urls_are_config_errors_without_echoing_credentials(core, url, message) -> None:
    with pytest.raises(core.ConfigError, match=message) as info:
        core.validate_url(url)
    assert "secretpw" not in str(info.value)


@pytest.mark.parametrize("token", ["", "abc\ndef", "abc def", "abc\x7f"])
def test_malformed_tokens_are_config_errors(core, token: str) -> None:
    with pytest.raises(core.ConfigError):
        core.validate_token(token)
    records = _collect(
        core, "http://127.0.0.1:9", [{"bucket": "b", "measurement": "m"}], token=token
    )
    assert records[0]["error_kind"] == "config"
    if token:
        assert token not in json.dumps(records)


@pytest.mark.parametrize(("path", "message"), [("truncated", "truncated"), ("interrupted", "")])
def test_cut_off_responses_are_query_errors(core, path: str, message: str) -> None:
    checks = [{"bucket": "b", "measurement": "power"}, {"bucket": "b", "measurement": "energy"}]
    with MockInfluxDB(TOKEN, "demo", DATA) as mock:
        records = _collect(core, f"{mock.url}/{path}", checks)
    assert [r.get("item") for r in records] == ["b power", None, "b energy", None]
    assert all(r["error_kind"] == "query" and message in r["error"] for r in records)


@pytest.mark.parametrize(
    "check",
    [
        "not-a-dict",
        {"measurement": "m"},
        {"bucket": "b"},
        {"bucket": "", "measurement": "m"},
        {"bucket": 1, "measurement": "m"},
        {"bucket": "b", "measurement": "m", "expected_values": "x"},
        {"bucket": "b", "measurement": "m", "expected_values": ["x"]},
        {"bucket": "b\n", "measurement": "m"},
    ],
)
def test_invalid_checks_become_global_config_errors(core, check) -> None:
    records = _collect(core, "http://127.0.0.1:9", [check])
    assert len(records) == 1
    assert records[0]["scope"] == "" and records[0]["error_kind"] == "config"


def test_no_checks_is_an_error(core) -> None:
    assert _collect(core, "http://127.0.0.1:9", [])[0]["error"] == "No checks configured"


def test_unparsable_timestamp_is_an_error(core) -> None:
    def fake_query(*_a, **_kw):
        return [{"_time": "garbage"}]

    records = _collect(core, "http://x", [{"bucket": "b", "measurement": "m"}], query=fake_query)
    assert "Cannot parse InfluxDB timestamp" in records[0]["error"]


def test_render_section(core) -> None:
    lines = core.render_section([{"item": "b ä", "x": 1}])
    assert lines == ["<<<influxdb2_freshness:sep(0)>>>", '{"item":"b ä","x":1}']
