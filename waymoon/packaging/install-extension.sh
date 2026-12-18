#!/usr/bin/env bash
# Install and enable the user-level Waymoon GNOME Shell extension.
set -euo pipefail

UUID="waymoon@jerry256254.github.io"
SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
UPGRADE=0
if [ "${1:-}" = "--upgrade" ]; then
  UPGRADE=1
  shift
fi
SOURCE=${1:-"$SCRIPT_DIR/../gnome-shell/$UUID"}
DEST="$HOME/.local/share/gnome-shell/extensions/$UUID"

if [ ! -f "$SOURCE/extension.js" ] || [ ! -f "$SOURCE/metadata.json" ]; then
  echo "Waymoon extension files not found in $SOURCE" >&2
  exit 1
fi
if [ -d "$DEST" ] && { ! cmp -s "$SOURCE/extension.js" "$DEST/extension.js" || ! cmp -s "$SOURCE/metadata.json" "$DEST/metadata.json"; }; then
  if [ "$UPGRADE" != 1 ]; then
    echo "Refusing to overwrite a different existing $DEST; use --upgrade to back it up first." >&2
    exit 1
  fi
  BACKUP_ROOT="$HOME/.local/share/waymoon/extension-backups"
  mkdir -p "$BACKUP_ROOT"
  BACKUP=$(mktemp -d "$BACKUP_ROOT/backup.XXXXXX")
  cp -a "$DEST/." "$BACKUP/"
  echo "Previous extension backed up to $BACKUP"
fi

mkdir -p "$DEST"
install -m 0644 "$SOURCE/extension.js" "$SOURCE/metadata.json" "$DEST/"
if command -v gnome-extensions >/dev/null 2>&1; then
  python3 - "$UUID" <<'PY'
import ast
import subprocess
import sys

uuid = sys.argv[1]
schema = "org.gnome.shell"
raw = subprocess.check_output(["gsettings", "get", schema, "enabled-extensions"], text=True).strip()
if raw.startswith("@as "):
    raw = raw[4:]
current = ast.literal_eval(raw)
if uuid not in current:
    current.append(uuid)
    subprocess.run(["gsettings", "set", schema, "enabled-extensions", repr(current)], check=True)
PY
  if gnome-extensions info "$UUID" >/dev/null 2>&1; then
    gnome-extensions enable "$UUID"
    echo "Enabled $UUID. Sign out and back in once to apply these extension files."
  else
    echo "Registered $UUID. Sign out and back in to load the bottom dock; GNOME 50 cannot add it to this running Shell."
  fi
else
  echo "Installed $DEST; enable it with GNOME Extensions after restarting GNOME Shell."
fi
