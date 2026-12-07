# Copyright (C) 2026 Michael Kranz <michasHL> - License: GNU General Public License v2
"""Lightweight Checkmk API test shims used only when Checkmk is not installed."""

from __future__ import annotations

import enum
import sys
import types
from dataclasses import dataclass
from typing import Any


def ensure_cmk_v2() -> None:
    try:
        import cmk.agent_based.v2  # noqa: F401

        return
    except ImportError:
        pass

    cmk_pkg = types.ModuleType("cmk")
    ab_pkg = types.ModuleType("cmk.agent_based")
    v2 = types.ModuleType("cmk.agent_based.v2")

    class State(enum.IntEnum):
        OK = 0
        WARN = 1
        CRIT = 2
        UNKNOWN = 3

    @dataclass(frozen=True)
    class Service:
        item: str | None = None

    @dataclass(frozen=True)
    class Result:
        state: State
        summary: str = ""
        notice: str = ""
        details: str | None = None

    @dataclass(frozen=True)
    class Metric:
        name: str
        value: float
        levels: tuple[float | None, float | None] | None = None
        boundaries: tuple[float | None, float | None] | None = None

    class AgentSection:
        def __init__(self, **kwargs: Any) -> None:
            self.__dict__.update(kwargs)

    class CheckPlugin:
        def __init__(self, **kwargs: Any) -> None:
            self.__dict__.update(kwargs)

    class GetRateError(Exception):
        pass

    _value_store: dict[str, Any] = {}

    def get_value_store() -> dict[str, Any]:
        return _value_store

    def get_rate(
        value_store: dict[str, Any],
        key: str,
        time: float,
        value: float,
        raise_overflow: bool = False,
    ) -> float:
        prev = value_store.get(key)
        value_store[key] = (time, value)
        if prev is None:
            raise GetRateError("Initialized counter")
        dt = time - prev[0]
        if dt <= 0:
            raise GetRateError("Zero time delta")
        dv = value - prev[1]
        if dv < 0 and raise_overflow:
            raise GetRateError("Counter wrap")
        return dv / dt

    def check_levels(
        *,
        value: float,
        levels_upper: Any = None,
        levels_lower: Any = None,
        metric_name: str | None = None,
        label: str | None = None,
        render_func: Any = str,
    ) -> Any:
        state = State.OK
        if levels_upper and levels_upper[0] == "fixed":
            warn, crit = levels_upper[1]
            if value >= crit:
                state = State.CRIT
            elif value >= warn:
                state = State.WARN
        if levels_lower and levels_lower[0] == "fixed":
            warn, crit = levels_lower[1]
            if value < crit:
                state = State.CRIT
            elif value < warn and state < State.WARN:
                state = State.WARN
        text = f"{label}: {render_func(value)}" if label else render_func(value)
        yield Result(state=state, summary=text)
        if metric_name:
            yield Metric(metric_name, value)

    render = types.SimpleNamespace(
        timespan=lambda s: f"{int(s)}s",
        bytes=lambda b: f"{int(b)} B",
    )

    v2.AgentSection = AgentSection  # type: ignore[attr-defined]
    v2.CheckPlugin = CheckPlugin  # type: ignore[attr-defined]
    v2.CheckResult = Any  # type: ignore[attr-defined]
    v2.DiscoveryResult = Any  # type: ignore[attr-defined]
    v2.GetRateError = GetRateError  # type: ignore[attr-defined]
    v2.Metric = Metric  # type: ignore[attr-defined]
    v2.Result = Result  # type: ignore[attr-defined]
    v2.Service = Service  # type: ignore[attr-defined]
    v2.State = State  # type: ignore[attr-defined]
    v2.StringTable = list[list[str]]  # type: ignore[attr-defined]
    v2.check_levels = check_levels  # type: ignore[attr-defined]
    v2.get_rate = get_rate  # type: ignore[attr-defined]
    v2.get_value_store = get_value_store  # type: ignore[attr-defined]
    v2.render = render  # type: ignore[attr-defined]

    sys.modules["cmk"] = cmk_pkg
    sys.modules["cmk.agent_based"] = ab_pkg
    sys.modules["cmk.agent_based.v2"] = v2


def ensure_cmk_server_side_calls_v1() -> None:
    """Minimal cmk.server_side_calls.v1 shim (only what this package uses)."""
    try:
        import cmk.server_side_calls.v1  # noqa: F401

        return
    except ImportError:
        pass

    cmk_pkg = sys.modules.get("cmk") or types.ModuleType("cmk")
    ssc_pkg = types.ModuleType("cmk.server_side_calls")
    v1 = types.ModuleType("cmk.server_side_calls.v1")

    @dataclass(frozen=True)
    class Secret:
        id: int
        format: str = "%s"
        pass_safely: bool = True

        def unsafe(self, template: str = "%s") -> Secret:
            return Secret(self.id, template, False)

    @dataclass(frozen=True)
    class IPConfig:
        address: str

    @dataclass(frozen=True)
    class HostConfig:
        name: str
        primary_ip_config: IPConfig

    @dataclass(frozen=True)
    class SpecialAgentCommand:
        command_arguments: Any
        stdin: str | None = None

    @dataclass(frozen=True)
    class SpecialAgentConfig:
        name: str
        parameter_parser: Any
        commands_function: Any

        def __call__(self, params: Any, host_config: Any) -> Any:
            return self.commands_function(self.parameter_parser(params), host_config)

    for name, obj in {
        "Secret": Secret,
        "HostConfig": HostConfig,
        "IPv4Config": IPConfig,
        "IPv6Config": IPConfig,
        "SpecialAgentCommand": SpecialAgentCommand,
        "SpecialAgentConfig": SpecialAgentConfig,
    }.items():
        setattr(v1, name, obj)

    sys.modules["cmk"] = cmk_pkg
    sys.modules["cmk.server_side_calls"] = ssc_pkg
    sys.modules["cmk.server_side_calls.v1"] = v1
