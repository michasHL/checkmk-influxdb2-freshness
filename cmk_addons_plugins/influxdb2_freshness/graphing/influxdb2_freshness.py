#!/usr/bin/env python3
# Copyright (C) 2026 Michael Kranz <michasHL> - License: GNU General Public License v2
"""Checkmk graphing v1 definitions (metrics, perfometers) for influxdb2_freshness."""

from __future__ import annotations

from cmk.graphing.v1 import Title
from cmk.graphing.v1.metrics import (
    Color,
    Metric,
    TimeNotation,
    Unit,
)
from cmk.graphing.v1.perfometers import (
    Closed,
    FocusRange,
    Open,
    Perfometer,
)

metric_influxdb2_data_age = Metric(
    name="influxdb2_data_age",
    title=Title("InfluxDB latest data point age"),
    unit=Unit(TimeNotation()),
    color=Color.BLUE,
)

perfometer_influxdb2_data_age = Perfometer(
    name="influxdb2_data_age",
    focus_range=FocusRange(Closed(0), Open(21600)),
    segments=["influxdb2_data_age"],
)
