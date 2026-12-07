#!/usr/bin/env python3
# Copyright (C) 2026 Michael Kranz <michasHL> - License: GNU General Public License v2
"""Checkmk special agent for InfluxDB 2.x data freshness.

Queries the InfluxDB 2.x HTTP API (/api/v2/query) from the Checkmk server and
prints <<<influxdb2_freshness:sep(0)>>> JSON lines for the influxdb2_freshness
check plugin.

The API token is normally passed as a Checkmk password store reference
(--token-id <id>:<file>), so the plaintext token never shows up in the
process list.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import http.client
import io
import json
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

# --- BEGIN SHARED CORE ---------------------------------------------------------
# This block is kept byte-identical in agents/plugins/mk_influxdb2_freshness so
# the agent plugin stays a single standalone file. tests/test_shared_core.py
# fails if the two copies drift apart.

SECTION_HEADER = "<<<influxdb2_freshness:sep(0)>>>"
DEFAULT_LOOKBACK = "-7d"
DEFAULT_TIMEOUT = 10.0
MAX_RESPONSE_BYTES = 16 * 1024 * 1024
MAX_ERROR_CHARS = 300

_LOOKBACK_RE = re.compile(r"-(?:[0-9]+(?:mo|ms|us|µs|ns|y|w|d|h|m|s))+")
_FLUX_ESCAPES = {
    "\\": "\\\\",
    '"': '\\"',
    "\n": "\\n",
    "\r": "\\r",
    "\t": "\\t",
}


class FreshnessError(Exception):
    """A query or configuration problem that must be reported, never hidden."""


class ConfigError(FreshnessError):
    pass


def shorten(text: str, limit: int = MAX_ERROR_CHARS) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


def validate_lookback(value: object) -> str:
    """Accept only negative Flux duration literals such as -7d or -1h30m."""
    if not isinstance(value, str) or not _LOOKBACK_RE.fullmatch(value):
        raise ConfigError(
            f"Invalid lookback {value!r}: use a negative Flux duration such as -7d or -12h"
        )
    return value


def validate_url(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ConfigError("InfluxDB URL is empty")
    url = value.strip()
    if any(ord(c) <= 32 or ord(c) == 127 for c in url):
        # http.client would reject it later with the whole URL in its error.
        raise ConfigError("Invalid InfluxDB URL: contains whitespace or control characters")
    try:
        parts = urllib.parse.urlsplit(url)
        parts.port  # noqa: B018 - raises ValueError for a bad port
    except ValueError:
        raise ConfigError("Invalid InfluxDB URL: cannot parse it") from None
    if "@" in parts.netloc:
        # Checked first, so no error message ever repeats the credentials.
        raise ConfigError("InfluxDB URL must not contain credentials")
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        # Without the URL: a mistyped one can hold credentials outside the netloc.
        raise ConfigError("Invalid InfluxDB URL: must start with http:// or https://")
    if parts.query or parts.fragment:
        raise ConfigError("Invalid InfluxDB URL: must be a base URL without '?' or '#'")
    return url


def validate_token(value: object) -> str:
    if not isinstance(value, str) or not value:
        raise ConfigError("InfluxDB API token is empty")
    if any(ord(c) <= 32 or ord(c) == 127 for c in value):
        # Rejected early: http.client would echo the whole header in its error.
        raise ConfigError("InfluxDB API token contains whitespace or control characters")
    return value


def redact(text: str, secret: str) -> str:
    """Remove the token from diagnostics before they reach the agent output."""
    if not secret:
        return text
    # A token that is part of the marker would survive; drop it instead. Replacing
    # until none is left also catches occurrences that a replacement creates.
    marker = "" if secret in "***" else "***"
    while secret in text:
        text = text.replace(secret, marker)
    return text


def validate_timeout(value: object) -> float:
    try:
        timeout = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        raise ConfigError(f"Invalid timeout {value!r}") from None
    if not 1 <= timeout <= 120:
        raise ConfigError(f"Timeout must be between 1 and 120 seconds, got {value!r}")
    return timeout


def flux_string(value: str) -> str:
    """Return value as a quoted Flux string literal (escapes quotes, \\ and ${)."""
    out = []
    for i, char in enumerate(value):
        if char == "$" and value[i + 1 : i + 2] == "{":
            out.append("\\$")
        else:
            out.append(_FLUX_ESCAPES.get(char, char))
    return '"' + "".join(out) + '"'


def build_flux_query(bucket: str, measurement: str, tag_key: str, lookback: str) -> str:
    """Latest _time per tag value (or for the whole measurement if tag_key is empty).

    last() runs per series and is pushed down to the storage engine, so the
    following group()/max() only sees one row per series.
    """
    lookback = validate_lookback(lookback)
    head = (
        f"from(bucket: {flux_string(bucket)})\n"
        f"  |> range(start: {lookback})\n"
        f"  |> filter(fn: (r) => r._measurement == {flux_string(measurement)})\n"
        f"  |> last()\n"
    )
    if tag_key:
        tag = flux_string(tag_key)
        return head + (
            f'  |> keep(columns: ["_time", {tag}])\n'
            f"  |> group(columns: [{tag}])\n"
            f'  |> max(column: "_time")\n'
        )
    return head + ('  |> keep(columns: ["_time"])\n  |> group()\n  |> max(column: "_time")\n')


def parse_iso_epoch(ts: object) -> float | None:
    if not isinstance(ts, str):
        return None
    s = ts.strip()
    if not s:
        return None
    if s.endswith(("Z", "z")):
        s = s[:-1] + "+00:00"
    # Python < 3.11 only accepts 3 or 6 fraction digits; InfluxDB sends 1 to 9.
    s = re.sub(r"\.(\d+)", lambda m: "." + m.group(1)[:6].ljust(6, "0"), s, count=1)
    try:
        parsed = dt.datetime.fromisoformat(s)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.timestamp()


def parse_flux_csv(body: str) -> list[dict[str, str]]:
    """Parse (annotated or plain) Flux CSV; raise if the result is an error table."""
    rows: list[dict[str, str]] = []
    header: list[str] | None = None
    try:
        parsed_rows = list(csv.reader(io.StringIO(body)))
    except csv.Error:
        # For example a field over the csv module's 128 KiB limit.
        raise FreshnessError("Malformed Flux CSV response from InfluxDB") from None
    for parsed in parsed_rows:
        if not parsed or all(not cell for cell in parsed):
            header = None
            continue
        if parsed[0].startswith("#"):
            continue
        if header is None:
            if not {"result", "table"} <= set(parsed) and "error" not in parsed:
                # For example an HTML login page from a proxy, sent with HTTP 200.
                raise FreshnessError("InfluxDB answered with something other than Flux CSV")
            header = parsed
            continue
        if len(parsed) != len(header):
            raise FreshnessError("Malformed Flux CSV response from InfluxDB")
        # zip(strict=...) needs Python 3.10; the lengths are checked above.
        row = dict(zip(header, parsed))  # noqa: B905
        if "error" in header and "reference" in header:
            # Not shortened here: query_flux redacts the token first, then shortens.
            raise FreshnessError(f"Flux query error: {row.get('error', '')}")
        rows.append(row)
    return rows


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow redirects: urllib would resend the Authorization header."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        raise FreshnessError(f"InfluxDB answered with HTTP {code} redirect; set the final URL")


def make_ssl_context(verify: bool = True, ca_bundle: str | None = None) -> ssl.SSLContext:
    if not verify:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx
    try:
        return ssl.create_default_context(cafile=ca_bundle or None)
    except (OSError, ssl.SSLError) as exc:
        raise ConfigError(f"Cannot load CA bundle {ca_bundle!r}: {exc}") from None


def _http_error_message(exc: urllib.error.HTTPError, token: str) -> str:
    detail = ""
    try:
        raw = exc.read(4096).decode("utf-8", errors="replace")
        detail = str(json.loads(raw).get("message") or "")
    except Exception:  # noqa: BLE001 - the HTTP status alone is still useful
        pass
    # Reason and message both come from the server, so both are redacted.
    message = f"HTTP {exc.code} {exc.reason}" + (f": {detail}" if detail else "")
    return shorten(redact(message, token))


def _read_body(resp: Any) -> bytes:
    """Read the whole response, bounded, and refuse bodies cut off early."""
    chunks: list[bytes] = []
    size = 0
    while True:
        chunk = resp.read(65536)
        if not chunk:
            break
        size += len(chunk)
        if size > MAX_RESPONSE_BYTES:
            raise FreshnessError("InfluxDB response too large")
        chunks.append(chunk)
    # http.client leaves "length" > 0 when the peer closes before Content-Length.
    if getattr(resp, "length", None):
        raise FreshnessError("InfluxDB response was truncated")
    return b"".join(chunks)


def query_flux(
    url: str,
    org: str,
    token: str,
    flux: str,
    timeout: float = DEFAULT_TIMEOUT,
    ssl_context: ssl.SSLContext | None = None,
) -> list[dict[str, str]]:
    token = validate_token(token)
    endpoint = f"{url.rstrip('/')}/api/v2/query?{urllib.parse.urlencode({'org': org})}"
    req = urllib.request.Request(
        endpoint,
        data=flux.encode("utf-8"),
        headers={
            "Authorization": f"Token {token}",
            "Content-Type": "application/vnd.flux",
            "Accept": "application/csv",
        },
        method="POST",
    )
    handlers: list[urllib.request.BaseHandler] = [_NoRedirect()]
    if ssl_context is not None:
        handlers.append(urllib.request.HTTPSHandler(context=ssl_context))
    opener = urllib.request.build_opener(*handlers)
    try:
        with opener.open(req, timeout=timeout) as resp:
            body = _read_body(resp)
    except FreshnessError as exc:
        raise type(exc)(redact(str(exc), token)) from None
    except urllib.error.HTTPError as exc:
        raise FreshnessError(f"InfluxDB query failed: {_http_error_message(exc, token)}") from None
    except http.client.InvalidURL:
        # Its message repeats the URL; validate_url() should already prevent this.
        raise FreshnessError("InfluxDB query failed: invalid URL") from None
    except (
        urllib.error.URLError,
        http.client.HTTPException,
        TimeoutError,
        OSError,
        ValueError,
    ) as exc:
        reason = redact(str(getattr(exc, "reason", exc)), token)
        raise FreshnessError(f"InfluxDB query failed: {shorten(reason)}") from None
    try:
        return parse_flux_csv(body.decode("utf-8", errors="replace"))
    except FreshnessError as exc:
        raise FreshnessError(shorten(redact(str(exc), token))) from None


def normalize_check(raw: object) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise ConfigError("Each check must be a JSON object")

    def text(key: str, required: bool) -> str:
        value = raw.get(key)
        if value is None or value == "":
            if required:
                raise ConfigError(f"Check is missing {key!r}")
            return ""
        if not isinstance(value, str) or not value.strip():
            raise ConfigError(f"Check field {key!r} must be a non-empty string")
        if any(ord(c) < 32 for c in value):
            raise ConfigError(f"Check field {key!r} contains control characters")
        # Kept as written: InfluxDB names may contain spaces.
        return value

    expected = raw.get("expected_values") or []
    if not isinstance(expected, list) or not all(
        isinstance(v, str) and v.strip() for v in expected
    ):
        raise ConfigError("'expected_values' must be a list of non-empty strings")
    bucket = text("bucket", True)
    tag_key = text("tag_key", False)
    if expected and not tag_key:
        raise ConfigError("'expected_values' needs 'tag_key'")
    return {
        "bucket": bucket,
        "measurement": text("measurement", True),
        "tag_key": tag_key,
        "expected_values": list(dict.fromkeys(expected)),
        "item_prefix": text("item_prefix", False).strip() or bucket.strip(),
    }


def describe_check(raw: object) -> str:
    if isinstance(raw, Mapping):
        return f"{raw.get('bucket', '?')}/{raw.get('measurement', '?')}"
    return "?"


def make_item(prefix: str, value: str) -> str:
    """Service item; the check plugin strips items the same way."""
    return f"{prefix} {value}".strip()


def scope_error(scope: str, error: str, kind: str = "config") -> dict[str, Any]:
    return {"scope": scope, "error": shorten(error), "error_kind": kind}


def _prefixes_overlap(a: str, b: str) -> bool:
    """True if a tag value under one prefix can produce an item of the other."""
    return a == b or a.startswith(f"{b} ") or b.startswith(f"{a} ")


def collect(
    *,
    url: str,
    org: str,
    token: str,
    checks: list[object],
    lookback: str,
    timeout: float,
    ssl_context: ssl.SSLContext | None,
    now: float | None = None,
    query: Callable[..., list[dict[str, str]]] = query_flux,
) -> list[dict[str, Any]]:
    """Run all checks; every problem ends up as an error record, never as silence."""

    def stamp() -> float:
        # Taken after each query, so a slow run never makes data look younger.
        return time.time() if now is None else now

    records: list[dict[str, Any]] = []
    # item -> {(check origin, raw tag value): label}. Keyed by the raw value, so tag
    # values that differ only in spaces collide even within one check.
    producers: dict[str, dict[tuple[str, str], str]] = {}

    def emit(record: dict[str, Any], origin: str) -> None:
        value = record["tag_value"]
        label = f"{origin[:-1]} = {value[:60]!r})" if record["tag_key"] else origin
        producers.setdefault(record["item"], {}).setdefault((origin, value), label)
        records.append(record)

    if not checks:
        return [scope_error("", "No checks configured")]

    normalized: list[tuple[int, object, dict[str, Any] | None, str]] = []
    for number, raw in enumerate(checks, 1):
        try:
            normalized.append((number, raw, normalize_check(raw), ""))
        except ConfigError as exc:
            normalized.append((number, raw, None, str(exc)))
    # A tag value can move between tag checks from one run to the next. With
    # overlapping prefixes its service would silently follow it, so refuse them.
    tag_prefixes = {n: c["item_prefix"] for n, _, c, _ in normalized if c and c["tag_key"]}
    overlaps = {
        n: [m for m, q in tag_prefixes.items() if m != n and _prefixes_overlap(p, q)]
        for n, p in tag_prefixes.items()
    }

    for number, raw, chk, problem in normalized:
        if chk is None:
            records.append(scope_error("", f"Invalid check {describe_check(raw)}: {problem}"))
            continue

        prefix, measurement, tag_key = chk["item_prefix"], chk["measurement"], chk["tag_key"]
        # One origin per configured check, so two checks on the same measurement
        # with different tag keys still count as two producers.
        origin = f"check {number} ({chk['bucket']}/{measurement}" + (
            f" by {tag_key})" if tag_key else ")"
        )
        base = {
            "bucket": chk["bucket"],
            "measurement": measurement,
            "tag_key": tag_key,
            "now": stamp(),
            "lookback": lookback,
        }
        if overlaps.get(number):
            others = ", ".join(str(m) for m in overlaps[number])
            records.append(
                {
                    **base,
                    "scope": prefix,
                    "error": shorten(
                        f"Tag check {number} item_prefix {prefix!r} overlaps tag check(s) "
                        f"{others}; give each tag check its own item_prefix"
                    ),
                    "error_kind": "config",
                }
            )
            continue
        try:
            rows = query(
                url,
                org,
                token,
                build_flux_query(chk["bucket"], measurement, tag_key, lookback),
                timeout=timeout,
                ssl_context=ssl_context,
            )
        except FreshnessError as exc:
            kind = "config" if isinstance(exc, ConfigError) else "query"
            targets = chk["expected_values"] if tag_key else [measurement]
            for value in targets:
                record = {**base, "item": make_item(prefix, value), "tag_value": value}
                emit({**record, "error": str(exc), "error_kind": kind}, origin)
            # Also for measurement checks: the collector service reports the failure
            # while a new check has no discovered service yet.
            records.append({**base, "scope": prefix, "error": str(exc), "error_kind": kind})
            continue
        base["now"] = stamp()

        seen: dict[str, tuple[str, float | None]] = {}
        for row in rows:
            value = row.get(tag_key, "") if tag_key else measurement
            if not value.strip():
                continue
            ts_str = row.get("_time", "")
            ts = parse_iso_epoch(ts_str)
            prev = seen.get(value)
            if prev is None or (ts is not None and (prev[1] is None or ts > prev[1])):
                seen[value] = (ts_str, ts)

        if tag_key:
            # Lets the check report "no data" for discovered tag values that vanished,
            # and the collector service report a tag query that found nothing.
            records.append({**base, "scope": prefix, "observed": len(seen)})
        else:
            seen.setdefault(measurement, ("", None))
        for value in dict.fromkeys(chk["expected_values"] + sorted(seen)):
            ts_str, ts = seen.get(value, ("", None))
            record = {
                **base,
                "item": make_item(prefix, value),
                "tag_value": value,
                "last_time_iso": ts_str if ts is not None else None,
                "last_timestamp": ts,
            }
            if ts_str and ts is None:
                shown = shorten(redact(ts_str, token), 60)
                record["error"] = f"Cannot parse InfluxDB timestamp {shown!r}"
                record["error_kind"] = "query"
            emit(record, origin)

    # Mark every record of a shared item, so no emission order can hide one.
    messages: dict[str, str] = {}
    for item, origins in producers.items():
        if len(origins) > 1:
            labels = list(dict.fromkeys(origins.values()))
            text = ", ".join(labels[:3]) + (
                f" and {len(labels) - 3} more" if len(labels) > 3 else ""
            )
            messages[item] = (
                f"Item is produced more than once ({text}); "
                "set a distinct item_prefix, or fix tag values that differ only in spaces"
            )
    for record in records:
        if record.get("item") in messages:
            record["error"] = messages[record["item"]]
            record["error_kind"] = "config"
    return records


def render_section(records: list[dict[str, Any]]) -> list[str]:
    return [SECTION_HEADER] + [
        json.dumps(rec, separators=(",", ":"), ensure_ascii=False) for rec in records
    ]


# --- END SHARED CORE -----------------------------------------------------------


def resolve_token_reference(reference: str) -> str:
    """Resolve '<id>:<file>' from the Checkmk password store.

    Checkmk 2.5 ships the public cmk.password_store.v1_unstable API. Checkmk 2.4
    has no public equivalent, so this falls back to cmk.utils.password_store.
    This is the only place in the package that touches a private Checkmk module.
    """
    if ":" not in reference:
        raise ConfigError("--token-id must have the form <id>:<password store file>")
    try:
        from cmk.password_store.v1_unstable import dereference_secret
    except ImportError:
        dereference_secret = None
    try:
        if dereference_secret is not None:
            return dereference_secret(reference).reveal()
        from cmk.utils import password_store  # Checkmk 2.4 fallback

        secret_id, store_file = reference.split(":", 1)
        return password_store.lookup(Path(store_file), secret_id)
    except ImportError:
        raise ConfigError("Checkmk password store API is not available") from None
    except Exception as exc:  # noqa: BLE001 - surface any store problem as config error
        raise ConfigError(f"Cannot read API token from password store: {exc}") from None


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Checkmk special agent for InfluxDB 2.x freshness")
    parser.add_argument(
        "--url", required=True, help="InfluxDB base URL, e.g. http://192.0.2.10:8086"
    )
    parser.add_argument("--org", required=True, help="InfluxDB organization name or ID")
    token = parser.add_mutually_exclusive_group(required=True)
    token.add_argument(
        "--token-id",
        help="Password store reference <id>:<file> (set by Checkmk)",
    )
    token.add_argument(
        "--token",
        help="Plaintext API token. Visible in the process list; use only for debugging.",
    )
    parser.add_argument(
        "--lookback", default=DEFAULT_LOOKBACK, help="Flux range start (default: -7d)"
    )
    parser.add_argument("--timeout", default=DEFAULT_TIMEOUT, help="HTTP timeout in seconds")
    parser.add_argument("--no-cert-check", action="store_true", help="Disable TLS verification")
    parser.add_argument(
        "--check",
        action="append",
        required=True,
        help="JSON object: {bucket, measurement, tag_key?, expected_values?, item_prefix?}",
    )
    return parser.parse_args(argv)


def run(args: argparse.Namespace) -> list[dict[str, Any]]:
    try:
        url = validate_url(args.url)
        timeout = validate_timeout(args.timeout)
        lookback = validate_lookback(args.lookback)
        if not args.org.strip():
            raise ConfigError("InfluxDB organization is empty")
        token = validate_token(
            args.token if args.token is not None else resolve_token_reference(args.token_id)
        )
        ssl_context = make_ssl_context(verify=not args.no_cert_check)
    except ConfigError as exc:
        return [scope_error("", str(exc))]

    checks: list[object] = []
    records: list[dict[str, Any]] = []
    for raw in args.check:
        try:
            checks.append(json.loads(raw))
        except json.JSONDecodeError as exc:
            records.append(scope_error("", f"Invalid --check JSON: {exc}"))
    return records + collect(
        url=url,
        org=args.org.strip(),
        token=token,
        checks=checks,
        lookback=lookback,
        timeout=timeout,
        ssl_context=ssl_context,
    )


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    sys.stdout.write("\n".join(render_section(run(args))) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
