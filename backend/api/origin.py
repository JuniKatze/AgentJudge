"""Exact browser-origin validation shared by HTTP and WebSocket boundaries."""

from __future__ import annotations

import os
from urllib.parse import urlsplit


Origin = tuple[str, str, int]


def _enabled(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def parse_origin(value: str) -> Origin | None:
    try:
        parsed = urlsplit(value.strip())
        port = parsed.port
    except ValueError:
        return None
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        return None
    return (
        parsed.scheme.lower(),
        parsed.hostname.rstrip(".").lower(),
        int(port or (443 if parsed.scheme.lower() == "https" else 80)),
    )


def _first_header(headers, name: str) -> str:
    return str(headers.get(name, "")).split(",", 1)[0].strip()


def request_origin(headers, scheme: str) -> Origin | None:
    trust_proxy = _enabled("AGENTJUDGE_TRUST_PROXY_HEADERS")
    external_scheme = scheme.lower()
    if external_scheme == "ws":
        external_scheme = "http"
    elif external_scheme == "wss":
        external_scheme = "https"
    authority = str(headers.get("host", "")).strip()
    if trust_proxy:
        external_scheme = _first_header(headers, "x-forwarded-proto") or external_scheme
        authority = _first_header(headers, "x-forwarded-host") or authority
    return parse_origin(f"{external_scheme}://{authority}")


def trusted_origins() -> set[Origin]:
    raw = os.environ.get("AGENTJUDGE_TRUSTED_ORIGINS", "")
    values: set[Origin] = set()
    for item in raw.split(","):
        if not item.strip():
            continue
        parsed = parse_origin(item)
        if parsed is None:
            raise ValueError(f"invalid AGENTJUDGE_TRUSTED_ORIGINS entry: {item!r}")
        values.add(parsed)
    return values


def browser_origin_allowed(
    origin: str, headers, scheme: str, *, require_origin: bool,
) -> bool:
    if not origin:
        return not require_origin
    supplied = parse_origin(origin)
    expected = request_origin(headers, scheme)
    if supplied is None or expected is None:
        return False
    return supplied == expected or supplied in trusted_origins()
