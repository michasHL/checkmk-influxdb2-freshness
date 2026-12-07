<p align="center"><img src="docs/images/icon.png" alt="influxdb2_freshness icon" width="72"></p>

# `influxdb2_freshness` for Checkmk

[![CI](https://github.com/michasHL/checkmk-influxdb2-freshness/actions/workflows/ci-release.yml/badge.svg)](https://github.com/michasHL/checkmk-influxdb2-freshness/actions/workflows/ci-release.yml)

Checkmk extension package (MKP) that checks how old the newest data point in an InfluxDB 2.x bucket is. You pick a bucket and a measurement, and optionally a tag key. Checkmk then gets one service per measurement or per tag value, with the age of the last point as a metric. A service goes WARN or CRIT when data stops arriving.

There are two ways to collect the data. Both produce the same agent section and the same services:

- A special agent that runs on the Checkmk server and queries InfluxDB over HTTP. Nothing is installed on the InfluxDB host. The API token stays in the Checkmk password store.
- A Linux agent plugin that runs on the InfluxDB host, or on any host that can reach it.

> Community package. It is not developed or supported by Checkmk GmbH. License: [GPL v2](LICENSE).

## Compatibility

| Requirement | Supported versions |
| :--- | :--- |
| Checkmk | 2.4.0 and later, 2.5.0 and later (all editions) |
| Checkmk plugin APIs | `cmk.agent_based.v2`, `cmk.rulesets.v1`, `cmk.graphing.v1`, `cmk.server_side_calls.v1` |
| InfluxDB | 2.x with the Flux endpoint `/api/v2/query`: self-hosted, Docker or InfluxDB Cloud. CI tests against 2.7 and 2.10. |
| Agent plugin host | Linux with Python 3.8 or later, standard library only |

InfluxDB 1.x and InfluxDB 3 are not supported. They do not run Flux on `/api/v2/query`.

## Monitored services

| Service | What it checks | Metric | Setup rule |
| :--- | :--- | :--- | :--- |
| `InfluxDB Freshness <prefix> <series>` | Age of the newest `_time` for one measurement, or for one tag value of a measurement | `influxdb2_data_age` with a perfometer | InfluxDB 2.x data freshness |
| `InfluxDB Freshness Collector` | Whether the collector could read its configuration and run every query | none | none |

`<prefix>` is the bucket name unless you set an item prefix. `<series>` is the tag value if you set a tag key, otherwise the measurement name.

Service states:

| Situation | State |
| :--- | :--- |
| Newest point is younger than the warning level | OK |
| Newest point is older than the warning or critical level (default 2 h and 6 h) | WARN or CRIT |
| No point within the lookback window (default 7 days), for an expected tag value or a tag value that was discovered before | CRIT |
| InfluxDB cannot be reached, returns an HTTP error, or the bucket does not exist | CRIT, with the error from InfluxDB |
| Configuration error for this service, for example a missing token, an invalid lookback or two checks that create the same service name | UNKNOWN |

The collector service shows problems that no freshness service exists for yet, for example a failed query on a new host or an invalid check in the configuration. A query error is CRIT, a configuration error is UNKNOWN, and a tag-based check whose query returned no tag values within the lookback window is WARN, even if other checks on the same bucket have data. A problem with one check does not change the state of the healthy freshness services.

## Installation

### 1. Install the MKP

Download `influxdb2_freshness-<version>.mkp` from the [releases page](https://github.com/michasHL/checkmk-influxdb2-freshness/releases) and check it against `SHA256SUMS`, or get it from [Checkmk Exchange](https://exchange.checkmk.com/).

As the site user (`omd su <site>`):

```bash
mkp add influxdb2_freshness-1.0.0.mkp
mkp enable influxdb2_freshness 1.0.0
```

Or in the web UI: **Setup > Maintenance > Extension packages > Upload package**. Then activate the changes.

### 2. Create a read-only InfluxDB token

The token needs read access to the buckets you want to check and nothing else. With the `influx` CLI:

```bash
influx auth create --org my-org --read-bucket <bucket-id> --description "Checkmk freshness"
```

[`examples/create-read-token.sh`](examples/create-read-token.sh) does the same for a list of bucket names.

### 3a. Special agent (recommended)

1. Save the token in **Setup > General > Passwords**.
2. Create a rule in **Setup > Agents > Other integrations > InfluxDB 2.x Data Freshness**:
   - **Protocol** and **TCP port**: default `HTTP` and `8086`. The special agent connects to the IP address of the monitored host.
   - **Custom base URL**: use this instead of protocol and port for InfluxDB Cloud, for a reverse proxy, or for a URL with a path prefix. Example: `https://eu-central-1-1.aws.cloud2.influxdata.com`.
   - **Organization**: the organization name or ID.
   - **InfluxDB 2.x API token**: pick the stored password.
   - **Flux lookback window**: a negative Flux duration such as `-7d` or `-24h`.
   - **Freshness checks**: one entry per bucket and measurement. See [check options](#check-options).
3. Assign the rule to the host that represents your InfluxDB server. For InfluxDB Cloud, create a host without an IP address and set **IP address family** to **No IP**.
4. Run a service discovery on the host.

Checkmk passes the token to the special agent as a password store reference (`--token-id <id>:<file>`), so the token does not show up in the process list or in `cmk -D`.

### 3b. Linux agent plugin

1. Copy the plugin from the Checkmk server to the host:

   ```bash
   scp ~/local/share/check_mk/agents/plugins/mk_influxdb2_freshness root@influx-host:/usr/lib/check_mk_agent/plugins/
   ssh root@influx-host chmod 0755 /usr/lib/check_mk_agent/plugins/mk_influxdb2_freshness
   ```

2. Create `/etc/check_mk/influxdb2_freshness.json` on the host. Start from [`examples/influxdb2_freshness.json`](examples/influxdb2_freshness.json):

   ```json
   {
     "url": "http://127.0.0.1:8086",
     "org": "my-org",
     "token_file": "/etc/check_mk/influxdb2.token",
     "lookback": "-7d",
     "checks": [
       {"bucket": "metrics", "measurement": "power", "tag_key": "site", "expected_values": ["site-a", "site-b"]}
     ]
   }
   ```

3. Put the token in `/etc/check_mk/influxdb2.token` and run `chmod 600` on it.

   The plugin runs as root and sends the token to the URL in the config. It therefore refuses a config file, token file or CLI profile that is not owned by root, that group or others can write, or that is not a regular file. It also refuses a token file that every user can read.
4. Run a service discovery on the host.

If the host already has a working `influx` CLI setup, you can leave out `url`, `org` and the token. The plugin then reads the active profile from `/root/.influxdbv2/configs`. If you set `url` but no token, the URL must point to the same server as the profile (same scheme, host and port), because the profile token belongs to that server. The host is compared as written: `localhost`, `127.0.0.1` and `::1` count as different servers, because they can be different listeners. The simplest setup leaves `url` out. See [`examples/influxdb2_freshness-cli-profile.json`](examples/influxdb2_freshness-cli-profile.json).

Without a config file the plugin prints nothing.

#### Agent plugin settings

| Key | Default | Meaning |
| :--- | :--- | :--- |
| `url` | from the CLI profile, else `http://127.0.0.1:8086` | InfluxDB base URL, `http://` or `https://`, without `?` or `#` |
| `org` | from the CLI profile | Organization name or ID |
| `token_file` | none | File with the API token. The plugin refuses a file that every user can read. |
| `token` | none | Token inline. The plugin refuses it if every user can read the config file. Prefer `token_file`. |
| `influx_configs_path` | `/root/.influxdbv2/configs` | `influx` CLI config file. The plugin reads it only when `url`, `org` or the token is missing. |
| `lookback` | `-7d` | Negative Flux duration |
| `timeout_seconds` | `10` | HTTP timeout per query, 1 to 120 |
| `verify_ssl` | `true` | Set to `false` to skip TLS certificate checks |
| `ca_bundle` | system CAs | PEM file with the CA that signed the InfluxDB certificate |
| `checks` | none | List of checks, see below |

### Check options

Each check has these fields. They are the same in the special agent rule and in the agent plugin config.

| Field | Required | Meaning |
| :--- | :--- | :--- |
| `bucket` | yes | Bucket name, used exactly as written |
| `measurement` | yes | Measurement name, used exactly as written |
| `tag_key` | no | Tag key. Creates one service per tag value. Without it there is one service for the whole measurement. |
| `expected_values` | no | Tag values that must have data. They get a service even before the first point arrives. Needs `tag_key`. |
| `item_prefix` | no | First part of the service name. Defaults to the bucket name. Set it when two checks on the same bucket would create the same service name. Each check with a `tag_key` needs its own prefix: no other tag check may use the same prefix, or the prefix followed by a space and more text. |

The check runs this Flux query. You can paste it into the InfluxDB Data Explorer to see what the plugin sees ([`examples/flux/latest-per-tag.flux`](examples/flux/latest-per-tag.flux)):

```flux
from(bucket: "metrics")
  |> range(start: -7d)
  |> filter(fn: (r) => r._measurement == "power")
  |> last()
  |> keep(columns: ["_time", "site"])
  |> group(columns: ["site"])
  |> max(column: "_time")
```

Bucket, measurement and tag key are escaped as Flux strings. The lookback must match a negative Flux duration such as `-7d` or `-1h30m`, anything else is rejected.

## Thresholds

Set the levels in **Setup > Services > Service monitoring rules > InfluxDB 2.x data freshness**. The default is WARN at 2 hours and CRIT at 6 hours. A series with no data in the lookback window is always CRIT. Pick a lookback that is longer than your CRIT level.

## Sample agent output

```text
<<<influxdb2_freshness:sep(0)>>>
{"bucket":"metrics","measurement":"power","tag_key":"site","now":1767268800.0,"lookback":"-7d","scope":"metrics"}
{"bucket":"metrics","measurement":"power","tag_key":"site","now":1767268800.0,"lookback":"-7d","item":"metrics site-a","tag_value":"site-a","last_time_iso":"2026-01-01T11:50:00Z","last_timestamp":1767268200.0}
{"bucket":"metrics","measurement":"power","tag_key":"site","now":1767268800.0,"lookback":"-7d","item":"metrics site-b","tag_value":"site-b","last_time_iso":null,"last_timestamp":null}
```

A line with `scope` marks a tag-based check that ran. It lets the check report a tag value that has disappeared as CRIT instead of "item not found". Errors show up as an `error` field on the affected line.

## Troubleshooting

| Symptom | Cause and fix |
| :--- | :--- |
| `HTTP 401 Unauthorized` | The token is wrong or was deleted. |
| `HTTP 404 ... could not find bucket` | The bucket name is wrong, or the token cannot read that bucket. |
| `HTTP 404 ... organization name ... not found` | The organization name does not match. Use the exact name or the ID. |
| `InfluxDB answered with something other than Flux CSV` | A proxy or login page answered instead of InfluxDB. Check the URL and the reverse proxy. |
| `HTTP 3xx redirect` | The agent does not follow redirects, because it would send the token to the new location. Set the final URL, usually `https://`. |
| `certificate verify failed` | Set `ca_bundle` (agent plugin) or use a trusted certificate. For a lab setup you can turn off certificate checks. |
| `Cannot read API token from password store` | The password was deleted or renamed in Setup. Edit the rule and pick the password again. |
| `Item is produced more than once` | Two checks create the same service name: set `item_prefix` on one of them. Or tag values differ only in leading or trailing spaces: clean up the data. |
| `... is world-readable; run chmod 600 on it` | The agent plugin found a token in a file every local user can read. |
| `... is writable by group or others` or `must be owned by root` | Another account could change the file and send the token elsewhere. Run `chown root:root` and `chmod 600` on it. |
| `The influx CLI profile token belongs to another server or path than 'url'` | The configured `url` differs from the CLI profile URL in scheme, host, port or base path. Remove `url` to use the profile's server, or set `token_file`. |
| `Tag check N item_prefix '...' overlaps tag check(s) M` | Two tag-based checks share an item prefix, so a tag value could move from one to the other unnoticed. Give each tag check its own `item_prefix`. |
| `InfluxDB API token contains whitespace or control characters` | The token was pasted with a line break or a space. Store it again without them. |
| Services missing after discovery | Look at the `InfluxDB Freshness Collector` service, or at the raw section with `cmk -d <host> \| grep -A20 influxdb2_freshness`. A line with `"scope":""` and an `error` is a problem with the whole configuration. |
| Rule set not shown after `mkp enable` | Run `omd reload apache` as the site user. |

To see the special agent command line, run `cmk -D <host>`. To run the special agent by hand as the site user, copy the command line from `cmk -D` and run it.

## Security

- The special agent gets the token as a password store reference, never as plaintext on the command line. `--token` exists for debugging only.
- On Checkmk 2.5 the special agent reads the password store through the public `cmk.password_store.v1_unstable` API. Checkmk 2.4 has no public API for this, so on 2.4 it falls back to `cmk.utils.password_store.lookup`. This is the only use of a private Checkmk module in this package.
- Both collectors refuse HTTP redirects, so the token is only sent to the configured URL.
- Agent output never contains the token. Error messages from InfluxDB or a proxy have the token replaced by `***`.
- The agent plugin only trusts files owned by root that group and others cannot write. It sends a CLI profile token only to the server of that profile.

Report security problems as described in [SECURITY.md](SECURITY.md).

## Development and contributing

```bash
python3 -m pip install -r requirements-dev.txt
pytest -v                      # unit tests, no Checkmk needed
ruff check . && ruff format --check .
shellcheck examples/*.sh tests/integration/*.sh
python3 build_mkp.py --source-dir . --out-dir dist .
```

The special agent and the agent plugin share their query code. The block between `BEGIN SHARED CORE` and `END SHARED CORE` must be identical in both files, and a unit test checks that. `tests/integration/real_influxdb.py` runs both collectors against a real InfluxDB server, and CI runs it against InfluxDB 2.7 and 2.10. CI also installs the MKP in Checkmk 2.4 and 2.5 containers and runs the special agent with a token from the real password store.

See [CONTRIBUTING.md](CONTRIBUTING.md) and [AGENTS.md](AGENTS.md).

## License

GNU General Public License v2.0. See [LICENSE](LICENSE).
