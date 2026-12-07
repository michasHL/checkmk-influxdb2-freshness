# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.0.0] - 2026-12-07

First public release. An unpublished private build used the same name and version; this release replaces it. Run `mkp remove influxdb2_freshness 1.0.0` before adding this one. Services keep their names, so existing installations keep their history.

### Added
- `item_prefix` check option. It replaces the bucket name in the service name, so two checks on the same bucket can produce different services.
- Agent output contains one scope line per tag-based check. A tag value that was discovered before and no longer has data within the lookback window goes CRIT with "No data received within lookback window" instead of disappearing.
- A check without a tag key reports CRIT when the measurement has no data within the lookback window. In 1.0.0 the service vanished.
- Error kinds. Query and HTTP errors are CRIT. Configuration errors and unreadable agent output are UNKNOWN.
- `InfluxDB Freshness Collector` service. It shows configuration and query problems that no freshness service exists for yet, for example a failed query on a new host.
- Both collectors report two checks that produce the same service name as a configuration error. Every affected record carries the error.
- Each tag-based check needs its own `item_prefix`: two tag checks whose prefixes are equal, or where one is the other plus a space and more text, are a configuration error. Otherwise a tag value that moves from one check to the other would silently change what its service monitors.
- Examples for the agent plugin config, a read-only token script and the Flux query.
- CI runs both collectors against real InfluxDB 2.7 and 2.10 servers. It installs the MKP in Checkmk 2.4 and 2.5 containers and runs the special agent with a token from the password store.

### Changed
- The special agent gets the API token as a password store reference (`--token-id`) instead of plaintext on the command line. The token no longer shows up in the process list or in `cmk -D`.
- The special agent and the agent plugin share one query implementation. A unit test checks that both copies are identical.
- The Flux query uses `last()` per series before grouping, so InfluxDB reads less data.
- The agent plugin reads the `influx` CLI profile only when the JSON config has no URL, organization or token.
- A configuration problem in one check no longer turns the healthy freshness services WARN. The collector service reports it instead.

### Fixed
- Bucket, measurement and tag key are escaped as Flux strings. A name with `"` or `${` no longer breaks the query.
- The lookback must be a negative Flux duration such as `-7d`. Setup rejects other values.
- Neither collector follows HTTP redirects, so the token is only sent to the configured URL.
- The agent plugin refuses a token in a file that every local user can read.
- The agent plugin refuses a config file, token file or CLI profile that is not owned by root or that group or others can write.
- The agent plugin sends a CLI profile token only to the server of that profile. Scheme, host, port and base path must match exactly (a trailing `/` does not count); `localhost` and `127.0.0.1` count as different servers, and IPv6 zone names keep their case.
- The special agent rule passes the lookback as `--lookback=-7d`. As two arguments, argparse read `-7d` as an option and the agent failed.
- The special agent puts IPv6 host addresses in brackets in the URL.
- A token with whitespace or control characters is a configuration error. Error messages from InfluxDB or a proxy, including the HTTP reason phrase, have the token replaced by `***` before they are shortened.
- A URL that cannot be parsed, for example with a bad port, is a configuration error. A URL with whitespace, control characters, a query or a fragment is rejected too. URL errors never repeat the URL, so a mistyped URL cannot leak credentials into agent output.
- Tag values that differ only in leading or trailing spaces produce one service name, so they are reported as a collision instead of overwriting each other, also within one check.
- The collector service warns about a tag-based check whose query found nothing, also when other checks on the same bucket have data.
- The agent plugin refuses a FIFO or device as config or token file without blocking on it.
- A response that ends early is a query error for that check. Before, it aborted the whole collector run.
- The agent plugin no longer crashes when it cannot read `/root/.influxdbv2/configs`.
- Timestamps with 1 to 9 fraction digits parse on Python 3.8 to 3.10.
- Responses larger than 16 MiB are rejected.
- A response that is not Flux CSV, for example an HTML login page sent with HTTP 200, and a CSV field over 128 KiB are query errors for that check. Before, the first counted as an empty result and the second aborted the whole run.
- The special agent rule passes the organization as `--org=<value>`, so a name that starts with `-` works.
- The agent plugin decodes TOML escapes in the `influx` CLI profile, for example `\"` in an organization name.
- Bucket, measurement and tag key are queried exactly as written, including leading or trailing spaces, and expected tag values are compared exactly. Only `item_prefix` is trimmed.
- Data age is measured from the end of each query instead of the start of the run, so a slow run cannot make data look fresher than it is.
- A timestamp that cannot be parsed is not copied into `last_time_iso`, and its error message has the token removed.
- A failed query of a check without a tag key also shows on the collector service, so a new check that has no service yet is not silent.
- An invalid check no longer turns a vanished tag value of another, working tag check UNKNOWN. It stays CRIT with "No data received". The global error applies only to items that no tag check covers.

[Unreleased]: https://github.com/michasHL/checkmk-influxdb2-freshness/compare/v1.0.0...HEAD
[1.0.0]: https://github.com/michasHL/checkmk-influxdb2-freshness/releases/tag/v1.0.0
