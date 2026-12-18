# Waymoon

**A compact GNOME voice-and-text bar for computer-use agents.**

Waymoon is an experimental, independently branded GNOME frontend built as a
rebranded fork of Freefall v0.3.0. It is not an official Freefall project.
Press **Ctrl+Alt+Space** to toggle a rounded command bar where you can speak
or type a command.

![Waymoon icon](waymoon/packaging/waymoon.svg)

## Features

- A compact bottom dock with a drag handle, input, Speak, Send/Stop,
  background minimization, and Settings; the default mode and all advanced
  controls stay in Settings.
- Translucent GTK4/libadwaita styling with optional compositor blur.
- Mistral, OpenAI, Anthropic, Gemini, OpenRouter, DeepSeek, Vercel AI Gateway,
  Ollama, LM Studio, vLLM, custom OpenAI-compatible URLs, and offline demo.
- Live model catalogs with capability badges, editable model IDs, a 24-hour
  cache, and stale-cache fallback.
- Provider-appropriate reasoning controls; automatic settings are labeled
  instead of exposing switches the backend would ignore.
- Mistral Voxtral, OpenAI, Deepgram, or custom speech transcription.
- GNOME Keyring for API keys, scoped to the selected base URL.
- Separate screen/text and audio consent, reset when the recipient changes.
- Dry-run by default; the existing Freefall safety gate remains in place.
- AppImage packaging and a GNOME custom keyboard shortcut.

## Desktop integration

The dock has no mode selector or permanent output panel. Backend output and
all advanced settings are in **Settings → Activity** and the other Settings
pages. Transient status messages are left-aligned and disappear automatically.

GNOME/Mutter does not provide the wlr-layer-shell protocol used by many other
Wayland desktops. Waymoon therefore includes a small user-level GNOME Shell
extension that positions only the window titled exactly `Waymoon` at the
bottom, sizes it, and keeps it above other windows. The drag handle allows
manual movement without the extension fighting the drag; showing the window
again or changing monitors restores the bottom dock position. Install it
explicitly:

```bash
.scratch/appimage/Waymoon-x86_64.AppImage extension
```

GNOME Shell 50 cannot load a newly installed extension into an already running
session. **Sign out and back in once after installation or an extension
update**; this is required on Wayland. The extension can be removed with GNOME
Extensions; disabling it restores the window's original geometry.

GTK CSS does not provide compositor blur. For real blur, install and enable
[Blur My Shell](https://github.com/aunetx/blur-my-shell), then either use
**Settings → About → Set up blur for Waymoon** or install with `--blur`.
Waymoon preserves unrelated rules, backs up the previous settings, adds only
`title:Waymoon`, and disables dynamic opacity so blur remains visible while
the bar has focus. It refuses changes that would affect every application.

## Architecture

Waymoon's bar is a frontend, not a second automation engine. Text and
transcribed speech are passed to the existing Freefall brain and native Linux
client. Screen capture, accessibility, input injection, consent, and safety
checks remain in the original backend.

```text
GTK bar ───── text ──────────────┐
                                 ├──> Waymoon config ──> Freefall brain / Linux client
Microphone ── speech provider ───┘
```

Waymoon writes its own trusted backend config and uses dedicated loopback
port `8766` by default, so an existing Freefall brain on `8765` cannot silently
override the selected provider. The Linux backend supports dry-run,
background, and guide modes. Background mode requires a target application;
the shared headless client refuses Drive mode.

## Requirements

- Linux x86_64 with GNOME on Wayland (X11 is a limited fallback).
- System Python with PyGObject, GTK4, and libadwaita.
- The Waymoon GNOME Shell extension for bottom placement on GNOME.
- Blur My Shell for optional real background blur.
- PipeWire for Wayland screen capture.
- `parec` and `pactl` for microphone capture and source selection.
- Provider credentials in the environment or GNOME Keyring when required.

The AppImage bundles the Freefall brain, its Python runtime, and the native
Linux client. The frontend uses the host GNOME Python/GI stack.

## Build

```bash
clients/linux/packaging/build-appimage.sh --waymoon
# Equivalent: make appimage-linux
```

The result is `.scratch/appimage/Waymoon-x86_64.AppImage`.

```bash
.scratch/appimage/Waymoon-x86_64.AppImage bubble
# Fully offline simulated screen and model:
.scratch/appimage/Waymoon-x86_64.AppImage bubble --fake
```

## Install and keyboard shortcut

```bash
bash waymoon/packaging/install-waymoon.sh .scratch/appimage/Waymoon-x86_64.AppImage
# Optional explicit compositor-blur setup:
bash waymoon/packaging/install-waymoon.sh --blur .scratch/appimage/Waymoon-x86_64.AppImage
```

The installer copies the AppImage to `~/.local/bin/waymoon`, installs the
desktop file and icon, and registers **Ctrl+Alt+Space**. It preserves
unrelated shortcuts. Install the bottom-bar extension separately with the
`extension` command above.

## Configuration and privacy

Settings are stored in `~/.config/waymoon/settings.json` and
`~/.config/waymoon/backend.toml`. Model catalogs are cached under
`~/.cache/waymoon`; custom endpoints have isolated cache entries.

API keys are read from their environment variable first and then from GNOME
Keyring. Keys can be saved from Settings with `secret-tool`; secrets are never
written to JSON, TOML, model caches, command arguments, or logs. Keyring
accounts are scoped to the base URL so changing endpoints does not silently
reuse a saved key elsewhere.

Screen/text and audio consent are separate. Changing the planner model,
endpoint, or speech recipient resets the corresponding consent. Microphone
capture prefers a real input over a `.monitor` source; set
`WAYMOON_AUDIO_SOURCE` to choose a specific PulseAudio/PipeWire source.
`FREEFALL_AUDIO_SOURCE` remains a legacy fallback.

See `waymoon/README.md` for frontend details.

## Development and tests

```bash
python3 waymoon/bubble.py --app-run "$HOME/.local/bin/waymoon"
PYTHONPATH=waymoon python3 -m unittest discover -s waymoon/tests -v
# Equivalent: make test-waymoon
uvx --from ruff ruff check waymoon
uvx --from ruff ruff format --check waymoon
```

## Attribution and license

Waymoon is a rebranded fork of **Freefall v0.3.0**. The backend and native
Linux client are derived from Freefall, copyright Freefall contributors.
Waymoon frontend and GNOME integration changes are copyright Waymoon
contributors.

Both portions are provided under the MIT license. See `LICENSE`, `NOTICE.md`,
and the preserved upstream documentation in `docs/upstream-freefall.md`.
