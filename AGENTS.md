# Agent Instructions

This repository contains a community Checkmk Extension Package (`.mkp`) for Checkmk 2.4+ / 2.5+, licensed under **GPLv2**.

## Hard Rules

- **Checkmk APIs only:** Use only supported public Checkmk 2.4+ / 2.5+ APIs:
  - `cmk.agent_based.v2` (`cmk_addons_plugins/<pkg>/agent_based/`)
  - `cmk.rulesets.v1` (`cmk_addons_plugins/<pkg>/rulesets/`)
  - `cmk.graphing.v1` (`cmk_addons_plugins/<pkg>/graphing/`)
  - `cmk.server_side_calls.v1` (`cmk_addons_plugins/<pkg>/server_side_calls/` + `libexec/`)
- **No legacy or private APIs:** Never import `cmk.base.*`, `cmk.gui.*`, `cmk.utils.*`, `agent_based_api.v1`, or `ValueSpec`. One exception: `resolve_token_reference` in the special agent falls back to `cmk.utils.password_store.lookup` on Checkmk 2.4, which has no public password store API. Use `cmk.password_store.v1_unstable` first and keep the fallback inside that function.
- **Shared core:** The code between `# --- BEGIN SHARED CORE` and `# --- END SHARED CORE` in `special_agent/agent_influxdb2_freshness.py` and `agents/plugins/mk_influxdb2_freshness` must be byte-identical. Change both copies together. `tests/test_core.py` fails if they differ. Imports stay outside the block.
- **Stable service names:** Items are `<item_prefix or bucket> <tag value or measurement>`. Do not change this format, it would make users lose their service history.
- **Zero-dependency agent plugins:**
  - Shell agent plugins (`agents/plugins/mk_*`) must be POSIX `#!/bin/sh`, use LF line endings, and pass `shellcheck` with 0 warnings.
  - Python agent plugins must use only the Python 3 standard library and run on Python 3.8. CI runs `mk_influxdb2_freshness` with Python 3.8 against a real InfluxDB.
- **No secrets or real infrastructure data:** Never emit credentials, private keys, or API tokens in agent output or error messages. Use only sanitized examples (RFC 5737 IPs, generic hostnames) in tests and docs. The special agent gets the token only as a password store reference (`--token-id`). Never pass a plaintext `Secret` to the command line. Do not follow HTTP redirects, the token would go with them.
- **Keep docs & changelog in sync:** Update `README.md` for any new service, metric, ruleset, or config option, and add user-visible changes under `[Unreleased]` in `CHANGELOG.md`.
- **Plain, human-sounding docs:** Apply `.agents/skills/unslop/SKILL.md` (vendored from [cursor/plugins `pstack/skills/unslop`](https://github.com/cursor/plugins/blob/main/pstack/skills/unslop/SKILL.md), MIT License, Copyright (c) 2026 Lauren Tan) when writing or editing `README.md`, release notes, or Checkmk Exchange descriptions.

## Verification Commands

Run all applicable checks before committing or opening a PR:

```bash
python3 -m pip install -r requirements-dev.txt

# Unit tests
pytest -v

# Python lint & formatting
ruff check .
ruff format --check .

# Shell script lint
shellcheck examples/*.sh tests/integration/*.sh

# Both collectors against a real InfluxDB 2.x (fresh server, not set up yet)
docker run -d --name influxdb -p 127.0.0.1:8086:8086 influxdb:2.10.1
python3 tests/integration/real_influxdb.py http://127.0.0.1:8086

# Deterministic .mkp build check
python3 build_mkp.py --source-dir . --out-dir dist .
```

## Versioning & Releases

- Follow SemVer (`X.Y.Z`). Keep `manifest.json` `"version"`, `CHANGELOG.md`, and `vX.Y.Z` release tags aligned.
- Never commit built `*.mkp` archives or `dist/` artifacts to git.
- Unit tests use the Checkmk API stubs in `tests/_cmk_stub.py`. Only the CI job `Verify MKP in Checkmk Container` runs the code against the real Checkmk APIs. Run `tests/integration/checkmk_container.sh` locally when you change rulesets or server-side calls.
