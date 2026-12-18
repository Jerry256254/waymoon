#!/usr/bin/env bash
# Install the GNOME bubble and register Ctrl+Alt+Space.
# Run manually after reviewing the paths; this script changes GNOME settings.
set -euo pipefail

if [ "$#" -ne 1 ]; then
  echo "usage: $0 /path/to/Freefall-GNOME-x86_64.AppImage" >&2
  exit 2
fi
SOURCE=$(realpath "$1")
TARGET="$HOME/.local/bin/freefall-gnome"
APPS="$HOME/.local/share/applications"
DESKTOP="$APPS/freefall-gnome.desktop"

if [ ! -f "$SOURCE" ]; then
  echo "AppImage not found: $SOURCE" >&2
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

mkdir -p "$(dirname "$TARGET")" "$APPS"
install -m 0755 "$SOURCE" "$TARGET"
cat >"$DESKTOP" <<EOF
[Desktop Entry]
Type=Application
Name=Freefall GNOME Bubble
Comment=Mluv nebo napiš příkaz do Freefall bubliny
Exec=$TARGET bubble
Icon=freefall
Terminal=false
Categories=Utility;
EOF
if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "$APPS" || true
fi

# Add one custom GNOME keybinding without replacing existing bindings.
python3 - "$TARGET bubble" <<'PY'
import ast
import subprocess
import sys

command = sys.argv[1]
schema = "org.gnome.settings-daemon.plugins.media-keys"
binding_schema = "org.gnome.settings-daemon.plugins.media-keys.custom-keybinding"
base = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/"

def get(key):
    return subprocess.check_output(["gsettings", "get", schema, key], text=True).strip()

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
        if ast.literal_eval(binding_get(candidate, "command")) == command:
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
binding_set(path, "name", '"Freefall GNOME Bubble"')
binding_set(path, "command", '"' + command + '"')
binding_set(path, "binding", '"<Ctrl><Alt>space"')
print(f"Registered Ctrl+Alt+Space at {path}")
PY

printf 'Installed %s\nDesktop file: %s\n' "$TARGET" "$DESKTOP"
