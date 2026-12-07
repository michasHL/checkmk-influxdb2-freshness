#!/usr/bin/env python3
# Copyright (C) 2026 Michael Kranz <michasHL> - License: GNU General Public License v2
"""Checkmk rulesets v1 SpecialAgent form for influxdb2_freshness."""

from __future__ import annotations

from cmk.rulesets.v1 import Help, Message, Title
from cmk.rulesets.v1.form_specs import (
    BooleanChoice,
    DefaultValue,
    DictElement,
    Dictionary,
    Integer,
    List,
    Password,
    SingleChoice,
    SingleChoiceElement,
    String,
    migrate_to_password,
    validators,
)
from cmk.rulesets.v1.rule_specs import SpecialAgent, Topic

# Same rule as validate_lookback() in the special agent.
LOOKBACK_REGEX = r"^-(?:[0-9]+(?:mo|ms|us|µs|ns|y|w|d|h|m|s))+$"


def _form_special_agent_influxdb2_freshness() -> Dictionary:
    return Dictionary(
        title=Title("InfluxDB 2.x Data Freshness"),
        help_text=Help(
            "Query an InfluxDB 2.x HTTP API directly from the Checkmk server to verify "
            "data recency without installing an agent plugin on the InfluxDB host."
        ),
        elements={
            "protocol": DictElement(
                parameter_form=SingleChoice(
                    title=Title("Protocol"),
                    elements=[
                        SingleChoiceElement(name="http", title=Title("HTTP")),
                        SingleChoiceElement(name="https", title=Title("HTTPS")),
                    ],
                    prefill=DefaultValue("http"),
                ),
                required=True,
            ),
            "port": DictElement(
                parameter_form=Integer(
                    title=Title("TCP port"),
                    prefill=DefaultValue(8086),
                    custom_validate=(validators.NetworkPort(),),
                ),
                required=True,
            ),
            "url_override": DictElement(
                parameter_form=String(
                    title=Title("Custom base URL (optional)"),
                    help_text=Help(
                        "Overrides protocol, host IP, and port (e.g. for InfluxDB Cloud "
                        "or reverse-proxied endpoints such as https://influx.example.com)."
                    ),
                ),
                required=False,
            ),
            "org": DictElement(
                parameter_form=String(
                    title=Title("Organization"),
                    custom_validate=(validators.LengthInRange(min_value=1),),
                ),
                required=True,
            ),
            "token": DictElement(
                parameter_form=Password(
                    title=Title("InfluxDB 2.x API token"),
                    custom_validate=(validators.LengthInRange(min_value=1),),
                    migrate=migrate_to_password,
                ),
                required=True,
            ),
            "no_cert_check": DictElement(
                parameter_form=BooleanChoice(
                    title=Title("Disable TLS certificate verification"),
                    prefill=DefaultValue(False),
                ),
                required=False,
            ),
            "lookback": DictElement(
                parameter_form=String(
                    title=Title("Flux lookback window"),
                    help_text=Help(
                        "How far back to look for data, as a negative Flux duration such as "
                        "-7d, -24h or -1h30m. Series without data in this window are CRIT."
                    ),
                    prefill=DefaultValue("-7d"),
                    custom_validate=(
                        validators.MatchRegex(
                            LOOKBACK_REGEX,
                            error_msg=Message("Use a negative Flux duration such as -7d or -12h."),
                        ),
                    ),
                ),
                required=False,
            ),
            "timeout": DictElement(
                parameter_form=Integer(
                    title=Title("HTTP timeout (seconds)"),
                    prefill=DefaultValue(10),
                    custom_validate=(validators.NumberInRange(min_value=1, max_value=120),),
                ),
                required=False,
            ),
            "checks": DictElement(
                parameter_form=List(
                    title=Title("Freshness checks"),
                    element_template=Dictionary(
                        elements={
                            "bucket": DictElement(
                                parameter_form=String(
                                    title=Title("Bucket"),
                                    custom_validate=(validators.LengthInRange(min_value=1),),
                                ),
                                required=True,
                            ),
                            "measurement": DictElement(
                                parameter_form=String(
                                    title=Title("Measurement"),
                                    custom_validate=(validators.LengthInRange(min_value=1),),
                                ),
                                required=True,
                            ),
                            "tag_key": DictElement(
                                parameter_form=String(
                                    title=Title("Group-by tag key (optional)"),
                                    help_text=Help(
                                        "Optional tag key to split freshness into one service per tag value."
                                    ),
                                ),
                                required=False,
                            ),
                            "expected_values": DictElement(
                                parameter_form=List(
                                    title=Title("Expected tag values (optional)"),
                                    help_text=Help(
                                        "Tag values that must have data. They are created as "
                                        "services even before the first data arrives, and go "
                                        "CRIT if no data shows up within the lookback window. "
                                        "Needs a group-by tag key."
                                    ),
                                    element_template=String(
                                        custom_validate=(validators.LengthInRange(min_value=1),),
                                    ),
                                ),
                                required=False,
                            ),
                            "item_prefix": DictElement(
                                parameter_form=String(
                                    title=Title("Item prefix (optional)"),
                                    help_text=Help(
                                        "Text in front of the tag value or measurement in the "
                                        "service name. Defaults to the bucket name. Set it when "
                                        "two checks on the same bucket would otherwise create "
                                        "the same service name. Each check with a tag key "
                                        "needs its own prefix."
                                    ),
                                ),
                                required=False,
                            ),
                        },
                    ),
                    custom_validate=(validators.LengthInRange(min_value=1),),
                ),
                required=True,
            ),
        },
    )


rule_spec_special_agent_influxdb2_freshness = SpecialAgent(
    name="influxdb2_freshness",
    title=Title("InfluxDB 2.x Data Freshness"),
    topic=Topic.APPLICATIONS,
    parameter_form=_form_special_agent_influxdb2_freshness,
)
