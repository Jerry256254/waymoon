"""Shared endpoint validation for planner and speech traffic."""

from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit


def is_loopback(host: str | None) -> bool:
    normalized = (host or "").strip().lower().rstrip(".")
    if normalized == "localhost" or normalized.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False


def validate_http_url(value: str, label: str, *, allow_empty: bool = False) -> None:
    """Require HTTPS except on loopback and reject embedded credentials."""
    if not value and allow_empty:
        return
    try:
        parsed = urlsplit(value)
        _ = parsed.port
    except ValueError as exc:
        raise ValueError(f"{label} is not a valid URL") from exc
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError(f"{label} must be an http(s) URL")
    if parsed.username or parsed.password or "@" in parsed.netloc:
        raise ValueError(f"{label} must not contain credentials")
    if parsed.query or parsed.fragment:
        raise ValueError(f"{label} must not contain a query or fragment")
    if parsed.scheme == "http" and not is_loopback(parsed.hostname):
        raise ValueError(f"{label} must use https:// unless it uses a loopback address")
