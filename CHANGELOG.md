# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.0.1] - 2026-12-07

First public release. The package was used privately as version 1.0.0 before and was never published. Services keep their names, so existing installations keep their history.

### Added
- `item_prefix` check option. It replaces the bucket name in the service name, so two checks on the same bucket can produce different services.
- Agent output contains one scope line per tag-based check. A tag value that was discovered before and no longer has data within the lookback window goes CRIT with "No data received within lookback window" instead of disappearing.
- A check without a tag key reports CRIT when the measurement has no data within the lookback window. In 1.0.0 the service vanished.
- Error kinds. Query and HTTP errors are CRIT. Configuration errors and unreadable agent output are UNKNOWN.
- Both collectors report two checks that produce the same service name as a configuration error.
- Examples for the agent plugin config, a read-only token script and the Flux query.
- CI runs both collectors against real InfluxDB 2.7 and 2.10 servers. It installs the MKP in Checkmk 2.4 and 2.5 containers and runs the special agent with a token from the password store.

### Changed
- The special agent gets the API token as a password store reference (`--token-id`) instead of plaintext on the command line. The token no longer shows up in the process list or in `cmk -D`.
- The special agent and the agent plugin share one query implementation. A unit test checks that both copies are identical.
- The Flux query uses `last()` per series before grouping, so InfluxDB reads less data.
- The agent plugin reads the `influx` CLI profile only when the JSON config has no URL, organization or token.

### Fixed
- Bucket, measurement and tag key are escaped as Flux strings. A name with `"` or `${` no longer breaks the query.
- The lookback must be a negative Flux duration such as `-7d`. Setup rejects other values.
- Neither collector follows HTTP redirects, so the token is only sent to the configured URL.
- The agent plugin refuses a token in a file that every local user can read.
- The agent plugin no longer crashes when it cannot read `/root/.influxdbv2/configs`.
- Timestamps with 1 to 9 fraction digits parse on Python 3.8 to 3.10.
- Responses larger than 16 MiB are rejected.

[Unreleased]: https://github.com/michasHL/checkmk-influxdb2-freshness/compare/v0.0.1...HEAD
[0.0.1]: https://github.com/michasHL/checkmk-influxdb2-freshness/releases/tag/v0.0.1
