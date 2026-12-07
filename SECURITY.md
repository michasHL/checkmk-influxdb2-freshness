# Security Policy

## Supported Versions

Security fixes are provided for the latest minor/patch release on the `main` branch targeting supported Checkmk 2.4+ / 2.5+ versions.

## Reporting a Vulnerability

This package handles InfluxDB API tokens. The special agent reads them from the Checkmk password store, and the agent plugin runs as `root` and reads them from a config or token file. Please **do not** report security vulnerabilities in public GitHub issues or pull requests.

Instead, report vulnerabilities privately with GitHub's private vulnerability reporting (**Security → Advisories → Report a vulnerability** in this repository).

Please include:
- Affected MKP version and Checkmk version
- Component involved (special agent, agent plugin, check plugin, or ruleset)
- Steps to reproduce or a minimal proof of concept (with any private hostnames/tokens redacted)
- Potential impact and any suggested remediation

We aim to acknowledge reports within 72 hours and coordinate a fix and release before public disclosure.
