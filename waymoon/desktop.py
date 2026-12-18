"""Read-only GNOME desktop integration status."""

from __future__ import annotations

import subprocess
from pathlib import Path


EXTENSION_UUID = "waymoon@jerry256254.github.io"


def extension_status() -> str:
    installed = any(
        (root / EXTENSION_UUID / "extension.js").is_file()
        for root in (
            Path.home() / ".local/share/gnome-shell/extensions",
            Path("/usr/share/gnome-shell/extensions"),
        )
    )
    try:
        result = subprocess.run(
            ["gnome-extensions", "list", "--enabled"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        result = None
    enabled = result is not None and result.returncode == 0 and EXTENSION_UUID in result.stdout.splitlines()
    if enabled:
        return "Waymoon GNOME extension: enabled"
    if installed:
        return "Waymoon GNOME extension: installed but not loaded; sign out and back in to activate the bottom dock"
    return "Waymoon GNOME extension: not installed (required for bottom placement on GNOME)"
