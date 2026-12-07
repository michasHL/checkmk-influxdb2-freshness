# Copyright (C) 2026 Michael Kranz <michasHL> - License: GNU General Public License v2
"""Shared pytest setup: import paths, Checkmk API shims and module loaders."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import pathlib
import sys
import types

ROOT = pathlib.Path(__file__).resolve().parents[1]
TESTS = ROOT / "tests"
PLUGINS = ROOT / "cmk_addons_plugins"
AGENT_PLUGIN = ROOT / "agents" / "plugins" / "mk_influxdb2_freshness"
SPECIAL_AGENT = PLUGINS / "influxdb2_freshness" / "special_agent" / "agent_influxdb2_freshness.py"

for path in (TESTS, PLUGINS):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from _cmk_stub import ensure_cmk_server_side_calls_v1, ensure_cmk_v2  # noqa: E402

ensure_cmk_v2()
ensure_cmk_server_side_calls_v1()


def load_agent_plugin() -> types.ModuleType:
    loader = importlib.machinery.SourceFileLoader("mk_influxdb2_freshness", str(AGENT_PLUGIN))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module
