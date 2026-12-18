"""GNOME Keyring storage for Waymoon API keys.

Secrets are read from the environment first and then from the user's default
keyring.  They are never written to Waymoon's JSON or TOML configuration.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
from urllib.parse import urlsplit


SERVICE = "io.github.jerry256254.Waymoon"


class KeyringError(RuntimeError):
    """The system keyring could not complete the requested operation."""


def available() -> bool:
    return shutil.which("secret-tool") is not None


def _account(kind: str, provider: str, scope: str = "") -> str:
    if not kind or not provider or ":" in kind or ":" in provider:
        raise ValueError("Invalid keyring account")
    normalized = scope.strip().rstrip("/")
    suffix = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16] if normalized else ""
    return f"{kind}:{provider}:{suffix}" if suffix else f"{kind}:{provider}"


def _label(kind: str, provider: str, scope: str) -> str:
    host = urlsplit(scope).hostname if scope else ""
    suffix = f" @ {host}" if host else ""
    return f"Waymoon {kind} API key ({provider}{suffix})"


def get(kind: str, provider: str, *, scope: str = "", timeout: float = 5.0) -> str | None:
    """Return a saved secret without printing it, or None when absent."""
    executable = shutil.which("secret-tool")
    if not executable:
        return None
    try:
        result = subprocess.run(
            [executable, "lookup", "service", SERVICE, "account", _account(kind, provider, scope)],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise KeyringError("GNOME Keyring is unavailable.") from exc
    if result.returncode != 0:
        return None
    return result.stdout.rstrip("\r\n") or None


def set_secret(kind: str, provider: str, secret: str, *, scope: str = "", timeout: float = 10.0) -> None:
    """Store a secret through stdin; the secret never appears in argv or logs."""
    if not secret or "\n" in secret or "\r" in secret:
        raise ValueError("API keys must be non-empty single-line values")
    executable = shutil.which("secret-tool")
    if not executable:
        raise KeyringError("secret-tool is missing; use the API key environment variable instead.")
    try:
        result = subprocess.run(
            [
                executable,
                "store",
                "--label",
                _label(kind, provider, scope),
                "service",
                SERVICE,
                "account",
                _account(kind, provider, scope),
            ],
            input=secret,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise KeyringError("Could not write to GNOME Keyring.") from exc
    if result.returncode != 0:
        raise KeyringError("GNOME Keyring refused the API key. Check that the keyring is unlocked.")


def clear(kind: str, provider: str, *, scope: str = "", timeout: float = 10.0) -> None:
    executable = shutil.which("secret-tool")
    if not executable:
        raise KeyringError("secret-tool is missing.")
    try:
        result = subprocess.run(
            [executable, "clear", "service", SERVICE, "account", _account(kind, provider, scope)],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise KeyringError("Could not update GNOME Keyring.") from exc
    if result.returncode != 0:
        raise KeyringError("GNOME Keyring could not remove the API key.")


def resolve(kind: str, provider: str, env_name: str, *, scope: str = "") -> tuple[str | None, str | None]:
    """Return (secret, source), where source is environment/keyring/None."""
    if env_name:
        value = os.environ.get(env_name)
        if value:
            return value, "environment"
    value = get(kind, provider, scope=scope)
    return (value, "keyring") if value else (None, None)
