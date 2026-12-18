#!/usr/bin/env bash
# Install Waymoon and register Ctrl+Alt+Space.
# Run manually after reviewing the paths; this script changes GNOME settings.
set -euo pipefail

BLUR=0
if [ "${1:-}" = "--blur" ]; then
  BLUR=1
  shift
fi
if [ "$#" -ne 1 ]; then
  echo "usage: $0 [--blur] /path/to/Waymoon-x86_64.AppImage" >&2
  exit 2
fi
SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
SOURCE=$(realpath "$1")
TARGET="$HOME/.local/bin/waymoon"
APPS="$HOME/.local/share/applications"
DESKTOP="$APPS/waymoon.desktop"
LEGACY_DESKTOP="$APPS/freefall-gnome.desktop"
ICONS="$HOME/.local/share/icons/hicolor/scalable/apps"
ICON="$ICONS/waymoon.svg"
ICON_SOURCE="$SCRIPT_DIR/waymoon.svg"

if [ ! -f "$SOURCE" ]; then
  echo "AppImage not found: $SOURCE" >&2
  exit 1
fi
if [ ! -f "$ICON_SOURCE" ]; then
  echo "Waymoon icon not found: $ICON_SOURCE" >&2
  exit 1
fi
if [ -e "$TARGET" ] && ! cmp -s "$SOURCE" "$TARGET"; then
  echo "Refusing to overwrite a different existing $TARGET" >&2
  exit 1
fi
if [ -e "$DESKTOP" ] && ! grep -qF "$TARGET bubble" "$DESKTOP"; then
  echo "Refusing to overwrite a different existing $DESKTOP" >&2
  exit 1
fi
if [ -e "$ICON" ] && ! cmp -s "$ICON_SOURCE" "$ICON"; then
  echo "Refusing to overwrite a different existing $ICON" >&2
  exit 1
fi
if [ -e "$LEGACY_DESKTOP.waymoon-backup" ]; then
  echo "Refusing to overwrite existing $LEGACY_DESKTOP.waymoon-backup" >&2
  exit 1
fi

mkdir -p "$(dirname "$TARGET")" "$APPS" "$ICONS"
install -m 0755 "$SOURCE" "$TARGET"
install -m 0644 "$ICON_SOURCE" "$ICON"
cat >"$DESKTOP" <<EOF
[Desktop Entry]
Type=Application
Name=Waymoon
Comment=Speak or type a command into the Waymoon dock
Exec=$TARGET bubble
Icon=waymoon
Terminal=false
Categories=Utility;
Keywords=assistant;voice;screen;GNOME;Waymoon;
EOF
if [ -f "$LEGACY_DESKTOP" ]; then
  mv "$LEGACY_DESKTOP" "$LEGACY_DESKTOP.waymoon-backup"
fi
if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "$APPS" || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -f -t "$HOME/.local/share/icons/hicolor" || true
fi

# Add one custom GNOME keybinding without replacing unrelated bindings.
# A launcher created by the earlier Freefall GNOME prototype is migrated.
python3 - "$TARGET bubble" <<'PY'
import ast
import subprocess
import sys

command = sys.argv[1]
schema = "org.gnome.settings-daemon.plugins.media-keys"
binding_schema = "org.gnome.settings-daemon.plugins.media-keys.custom-keybinding"
base = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/"


def get(key):
    raw = subprocess.check_output(["gsettings", "get", schema, key], text=True).strip()
    return raw[4:] if raw.startswith("@as ") else raw


def set_value(key, value):
    subprocess.run(["gsettings", "set", schema, key, value], check=True)


def binding_get(path, key):
    return subprocess.check_output(
        ["gsettings", "get", f"{binding_schema}:{path}", key], text=True
    ).strip()


def binding_set(path, key, value):
    subprocess.run(["gsettings", "set", f"{binding_schema}:{path}", key, value], check=True)


bindings = ast.literal_eval(get("custom-keybindings"))
path = None
for candidate in bindings:
    try:
        current = ast.literal_eval(binding_get(candidate, "command"))
        if current == command or current.endswith("/freefall-gnome bubble"):
            path = candidate
            break
    except (ValueError, subprocess.CalledProcessError):
        pass
if path is None:
    for number in range(100):
        candidate = base + f"custom{number}/"
        if candidate not in bindings:
            path = candidate
            bindings.append(candidate)
            break
    if path is None:
        raise SystemExit("No free GNOME custom-keybinding slot")
    set_value("custom-keybindings", str(bindings))
binding_set(path, "name", '"Waymoon"')
binding_set(path, "command", '"' + command + '"')
binding_set(path, "binding", '"<Ctrl><Alt>space"')
print(f"Registered Ctrl+Alt+Space at {path}")
PY

if [ "$BLUR" = 1 ]; then
  PYTHONPATH="$SCRIPT_DIR/.." python3 -m blur --apply
fi
if ! /usr/bin/python3 -c 'import gi; gi.require_version("Gtk4LayerShell", "1.0")' >/dev/null 2>&1; then
  echo "Warning: install gtk4-layer-shell for reliable bottom anchoring on Wayland." >&2
fi
printf 'Installed %s\nDesktop file: %s\nIcon: %s\n' "$TARGET" "$DESKTOP" "$ICON"
