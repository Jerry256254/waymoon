"""Optional GNOME Blur My Shell integration for the Waymoon bar."""

from __future__ import annotations

import ast
import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path


SCHEMA = "org.gnome.shell.extensions.blur-my-shell.applications"
RULE = "title:Waymoon"
EXTENSION = "blur-my-shell@aunetx"


class BlurError(RuntimeError):
    pass


@dataclass(frozen=True)
class BlurStatus:
    available: bool
    enabled: bool = False
    whitelisted: bool = False
    enable_all: bool = False
    detail: str = ""


def schema_directory() -> Path | None:
    for root in (Path.home() / ".local/share/gnome-shell/extensions", Path("/usr/share/gnome-shell/extensions")):
        candidate = root / EXTENSION / "schemas"
        if (candidate / "gschemas.compiled").is_file():
            return candidate
    return None


def _environment(schema_dir: Path) -> dict[str, str]:
    env = os.environ.copy()
    env["GSETTINGS_SCHEMA_DIR"] = str(schema_dir)
    return env


def _get(schema_dir: Path, key: str) -> str:
    return subprocess.check_output(["gsettings", "get", SCHEMA, key], env=_environment(schema_dir), text=True).strip()


def _set(schema_dir: Path, key: str, value: str) -> None:
    subprocess.run(["gsettings", "set", SCHEMA, key, value], env=_environment(schema_dir), check=True)


def _list(raw: str) -> list[str]:
    if raw.startswith("@as "):
        raw = raw[4:]
    value = ast.literal_eval(raw)
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise BlurError("Blur My Shell returned an invalid list setting")
    return value


def status() -> BlurStatus:
    schema_dir = schema_directory()
    if schema_dir is None:
        return BlurStatus(False, detail="Blur My Shell is not installed")
    try:
        enabled = _get(schema_dir, "blur") == "true"
        enable_all = _get(schema_dir, "enable-all") == "true"
        whitelist = _list(_get(schema_dir, "whitelist"))
        detail = (
            "Enabled for Waymoon" if enabled and (enable_all or RULE in whitelist) else "Not configured for Waymoon"
        )
        return BlurStatus(True, enabled, RULE in whitelist, enable_all, detail)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        return BlurStatus(True, detail=f"Could not read Blur My Shell settings: {exc}")


def configure() -> tuple[BlurStatus, Path | None]:
    """Enable blur only for Waymoon, preserving every unrelated setting."""
    schema_dir = schema_directory()
    if schema_dir is None:
        raise BlurError("Install Blur My Shell and enable it before configuring Waymoon blur.")
    keys = subprocess.check_output(
        ["gsettings", "list-keys", SCHEMA], env=_environment(schema_dir), text=True
    ).splitlines()
    values = {key: _get(schema_dir, key) for key in keys}
    enable_all = values["enable-all"] == "true"
    enabled = values["blur"] == "true"
    blacklist = _list(values["blacklist"])
    if RULE in blacklist:
        raise BlurError("Waymoon is in the Blur My Shell blacklist; remove that rule manually first.")
    if enable_all and not enabled:
        raise BlurError(
            "Enable-all is on. Enabling blur now would affect every app; configure it manually in Blur My Shell."
        )
    dynamic_opacity = values["dynamic-opacity"] == "true"
    if enable_all and dynamic_opacity:
        raise BlurError(
            "Dynamic opacity is on for all apps; change it manually in Blur My Shell before using Waymoon blur."
        )
    if enabled and (enable_all or RULE in _list(values["whitelist"])) and not dynamic_opacity:
        return status(), None

    config_dir = Path.home() / ".config/waymoon"
    config_dir.mkdir(parents=True, exist_ok=True)
    number = 0
    while True:
        suffix = "" if number == 0 else f"-{number}"
        backup = config_dir / f"blur-my-shell-backup{suffix}.json"
        if not backup.exists():
            break
        number += 1
    backup.write_text(json.dumps({"schema": SCHEMA, "values": values}, indent=2) + "\n", encoding="utf-8")
    whitelist = _list(values["whitelist"])
    if RULE not in whitelist:
        whitelist.append(RULE)
        _set(schema_dir, "whitelist", repr(whitelist))
    _set(schema_dir, "dynamic-opacity", "false")
    _set(schema_dir, "blur", "true")
    return status(), backup


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Configure GNOME blur for the Waymoon bar")
    parser.add_argument("--apply", action="store_true", help="back up settings and enable blur only for Waymoon")
    args = parser.parse_args()
    if args.apply:
        result, backup = configure()
        if backup:
            print(f"Backup: {backup}")
    else:
        result = status()
    print(result.detail)
    return 0 if result.available and (result.enabled or not args.apply) else 1


if __name__ == "__main__":
    raise SystemExit(main())
