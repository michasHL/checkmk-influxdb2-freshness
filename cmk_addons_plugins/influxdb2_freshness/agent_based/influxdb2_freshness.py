#!/usr/bin/env python3
# Copyright (C) 2026 Michael Kranz <michasHL> - License: GNU General Public License v2
"""Checkmk agent_based v2 plugin for InfluxDB 2.x data freshness."""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from cmk.agent_based.v2 import (
    AgentSection,
    CheckPlugin,
    CheckResult,
    DiscoveryResult,
    Result,
    Service,
    State,
    StringTable,
    check_levels,
    render,
)

DEFAULT_LEVELS = ("fixed", (7200.0, 21600.0))


@dataclass(frozen=True)
class Series:
    item: str
    measurement: str
    now: float | None
    lookback: str
    last_time_iso: str | None = None
    last_timestamp: float | None = None
    error: str | None = None
    error_kind: str = "query"


@dataclass(frozen=True)
class Scope:
    """Result of one check, or a global problem if prefix is empty.

    Only tag checks (tag_key set) speak for items that vanished; a failed
    measurement check only reaches the collector service.
    """

    prefix: str
    lookback: str
    error: str | None = None
    error_kind: str = "config"
    observed: int | None = None
    measurement: str = ""
    tag_key: str = ""


@dataclass
class Section:
    series: dict[str, Series] = field(default_factory=dict)
    scopes: list[Scope] = field(default_factory=list)


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def parse_influxdb2_freshness(string_table: StringTable) -> Section:
    section = Section()
    for row in string_table:
        if not row or not row[0].strip():
            continue
        try:
            obj = json.loads(row[0])
        except ValueError:
            section.scopes.append(Scope("", "", "Unparsable agent output line", "invalid"))
            continue
        if not isinstance(obj, dict):
            continue
        error = _text(obj.get("error"))
        # Records from agent plugin 1.0.0 have no error_kind; their errors were CRIT.
        kind = obj["error_kind"] if obj.get("error_kind") in ("config", "invalid") else "query"
        lookback = _text(obj.get("lookback")) or "?"

        if isinstance(obj.get("scope"), str) and "item" not in obj:
            observed = _number(obj.get("observed"))
            section.scopes.append(
                Scope(
                    prefix=obj["scope"],
                    lookback=lookback,
                    error=error,
                    error_kind=kind,
                    observed=None if observed is None else int(observed),
                    measurement=_text(obj.get("measurement")) or "",
                    tag_key=_text(obj.get("tag_key")) or "",
                )
            )
            continue

        item = (_text(obj.get("item")) or "").strip()
        if not item:
            continue
        last_ts = obj.get("last_timestamp")
        if last_ts is not None and _number(last_ts) is None and not error:
            error, kind = f"Invalid timestamp in agent output: {last_ts!r}", "invalid"
        section.series[item] = Series(
            item=item,
            measurement=_text(obj.get("measurement")) or "",
            now=_number(obj.get("now")),
            lookback=lookback,
            last_time_iso=_text(obj.get("last_time_iso")),
            last_timestamp=_number(last_ts),
            error=error,
            error_kind=kind,
        )
    return section


def discover_influxdb2_freshness(section: Section) -> DiscoveryResult:
    for item in sorted(section.series):
        yield Service(item=item)


def _error_result(error: str, kind: str) -> Result:
    """Failed queries are CRIT (data freshness unknown); everything else is UNKNOWN."""
    return Result(state=State.CRIT if kind == "query" else State.UNKNOWN, summary=error)


def _check_missing(item: str, section: Section) -> CheckResult:
    # A global error (an invalid check, a broken config) only counts when no tag
    # check claims the item: that check knows whether its tag value vanished.
    matching = [
        s for s in section.scopes if s.prefix and s.tag_key and item.startswith(f"{s.prefix} ")
    ] or [s for s in section.scopes if not s.prefix]
    errors = [s for s in matching if s.error]
    if errors:
        for scope in errors:
            yield _error_result(scope.error or "", scope.error_kind)
        return
    if matching:
        yield Result(
            state=State.CRIT,
            summary=f"No data received within lookback window ({matching[0].lookback})",
        )
    # No matching scope: Checkmk itself reports the item as missing.


def check_influxdb2_freshness(
    item: str,
    params: Mapping[str, Any],
    section: Section,
) -> CheckResult:
    entry = section.series.get(item)
    if entry is None:
        yield from _check_missing(item, section)
        return
    if entry.error:
        yield _error_result(entry.error, entry.error_kind)
        return
    if entry.last_timestamp is None:
        yield Result(
            state=State.CRIT,
            summary=f"No data received within lookback window ({entry.lookback})",
        )
        return
    if entry.now is None:
        yield Result(state=State.UNKNOWN, summary="Agent output has no reference time")
        return

    yield from check_levels(
        value=max(0.0, entry.now - entry.last_timestamp),
        levels_upper=params.get("data_age", DEFAULT_LEVELS),
        metric_name="influxdb2_data_age",
        label="Last data point",
        render_func=render.timespan,
    )
    if entry.last_time_iso:
        yield Result(
            state=State.OK,
            summary=f"Timestamp {entry.last_time_iso} (measurement {entry.measurement})",
        )


def discover_influxdb2_freshness_collector(section: Section) -> DiscoveryResult:
    yield Service()


def check_influxdb2_freshness_collector(section: Section) -> CheckResult:
    """Report problems that no freshness service may exist for yet.

    A failed tag query or a broken configuration produces no series on a new
    host, so without this service the failure would only be in the raw output.
    """
    for scope in section.scopes:
        if scope.error:
            where = scope.prefix if scope.tag_key else f"{scope.prefix} {scope.measurement}"
            where = f"{where.strip()}: " if where.strip() else ""
            yield _error_result(f"{where}{scope.error}", scope.error_kind)
        elif scope.observed == 0:
            yield Result(
                state=State.WARN,
                summary=f"{scope.prefix}: no tag values within lookback window ({scope.lookback})",
            )
    failed = sum(1 for entry in section.series.values() if entry.error)
    yield Result(
        state=State.OK,
        summary=f"{len(section.series)} series"
        + (f", {failed} with errors (see their services)" if failed else ""),
    )


agent_section_influxdb2_freshness = AgentSection(
    name="influxdb2_freshness",
    parse_function=parse_influxdb2_freshness,
)

check_plugin_influxdb2_freshness = CheckPlugin(
    name="influxdb2_freshness",
    service_name="InfluxDB Freshness %s",
    discovery_function=discover_influxdb2_freshness,
    check_function=check_influxdb2_freshness,
    check_default_parameters={"data_age": DEFAULT_LEVELS},
    check_ruleset_name="influxdb2_freshness",
)

check_plugin_influxdb2_freshness_collector = CheckPlugin(
    name="influxdb2_freshness_collector",
    sections=["influxdb2_freshness"],
    service_name="InfluxDB Freshness Collector",
    discovery_function=discover_influxdb2_freshness_collector,
    check_function=check_influxdb2_freshness_collector,
)
