#!/usr/bin/env python3
# Copyright (C) 2026 Michael Kranz <michasHL> - License: GNU General Public License v2
"""Checkmk server_side_calls v1 configuration for the influxdb2_freshness special agent."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from cmk.server_side_calls.v1 import (
    HostConfig,
    Secret,
    SpecialAgentCommand,
    SpecialAgentConfig,
)


@dataclass(frozen=True)
class _CheckDef:
    bucket: str
    measurement: str
    tag_key: str = ""
    expected_values: tuple[str, ...] = ()
    item_prefix: str = ""


@dataclass(frozen=True)
class _Params:
    protocol: str
    port: int
    org: str
    token: Secret
    checks: tuple[_CheckDef, ...]
    url_override: str | None = None
    no_cert_check: bool = False
    lookback: str = "-7d"
    timeout: int = 10


def _parse_params(raw: Mapping[str, Any]) -> _Params:
    checks = tuple(
        _CheckDef(
            bucket=str(c["bucket"]),
            measurement=str(c["measurement"]),
            tag_key=str(c.get("tag_key") or ""),
            expected_values=tuple(str(v) for v in (c.get("expected_values") or [])),
            item_prefix=str(c.get("item_prefix") or ""),
        )
        for c in raw.get("checks", [])
    )
    return _Params(
        protocol=str(raw.get("protocol", "http")),
        port=int(raw.get("port", 8086)),
        org=str(raw["org"]),
        token=raw["token"],
        checks=checks,
        url_override=str(raw["url_override"]) if raw.get("url_override") else None,
        no_cert_check=bool(raw.get("no_cert_check", False)),
        lookback=str(raw.get("lookback", "-7d")),
        timeout=int(raw.get("timeout", 10)),
    )


def _commands_function(
    params: _Params,
    host_config: HostConfig,
) -> Iterable[SpecialAgentCommand]:
    if params.url_override:
        url = params.url_override
    else:
        address = host_config.primary_ip_config.address
        # Checkmk passes IPv6 literals without brackets.
        host = f"[{address}]" if ":" in address else address
        url = f"{params.protocol}://{host}:{params.port}"

    args: list[str | Secret] = [
        "--url",
        url,
        # One argument: an organization name may start with "-".
        f"--org={params.org}",
        # Passing the Secret itself makes Checkmk put "<id>:<store file>" on the
        # command line instead of the token (MON-12).
        "--token-id",
        params.token,
        # One argument: argparse would read a separate "-7d" as an option.
        f"--lookback={params.lookback}",
        "--timeout",
        str(params.timeout),
    ]
    if params.no_cert_check:
        args.append("--no-cert-check")

    for chk in params.checks:
        payload: dict[str, Any] = {
            "bucket": chk.bucket,
            "measurement": chk.measurement,
        }
        if chk.tag_key:
            payload["tag_key"] = chk.tag_key
        if chk.expected_values:
            payload["expected_values"] = list(chk.expected_values)
        if chk.item_prefix:
            payload["item_prefix"] = chk.item_prefix
        args.extend(["--check", json.dumps(payload, separators=(",", ":"))])

    yield SpecialAgentCommand(command_arguments=args)


special_agent_influxdb2_freshness = SpecialAgentConfig(
    name="influxdb2_freshness",
    parameter_parser=_parse_params,
    commands_function=_commands_function,
)
