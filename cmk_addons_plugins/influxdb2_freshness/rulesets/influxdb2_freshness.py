#!/usr/bin/env python3
# Copyright (C) 2026 Michael Kranz <michasHL> - License: GNU General Public License v2
"""Checkmk rulesets v1 definitions for influxdb2_freshness."""

from __future__ import annotations

from cmk.rulesets.v1 import Title
from cmk.rulesets.v1.form_specs import (
    DefaultValue,
    DictElement,
    Dictionary,
    LevelDirection,
    SimpleLevels,
    TimeMagnitude,
    TimeSpan,
)
from cmk.rulesets.v1.rule_specs import (
    CheckParameters,
    HostAndItemCondition,
    Topic,
)


def _form_influxdb2_freshness() -> Dictionary:
    return Dictionary(
        elements={
            "data_age": DictElement(
                parameter_form=SimpleLevels(
                    title=Title("Maximum age of the latest InfluxDB data point"),
                    level_direction=LevelDirection.UPPER,
                    form_spec_template=TimeSpan(
                        displayed_magnitudes=[
                            TimeMagnitude.DAY,
                            TimeMagnitude.HOUR,
                            TimeMagnitude.MINUTE,
                        ]
                    ),
                    prefill_fixed_levels=DefaultValue((7200.0, 21600.0)),
                ),
                required=False,
            ),
        },
    )


rule_spec_influxdb2_freshness = CheckParameters(
    name="influxdb2_freshness",
    title=Title("InfluxDB 2.x data freshness"),
    topic=Topic.APPLICATIONS,
    parameter_form=_form_influxdb2_freshness,
    condition=HostAndItemCondition(item_title=Title("Bucket and series")),
)
