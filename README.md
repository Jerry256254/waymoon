# Waymoon

**A GNOME voice-and-text bubble for computer-use agents.**

Waymoon is an experimental, independently branded GNOME frontend built as a
rebranded fork of Freefall v0.3.0. It is not an official Freefall project.
Press **Ctrl+Alt+Space** to open a small bubble where you can speak or type a
command.

![Waymoon icon](waymoon/packaging/waymoon.svg)

## Features

- GTK4/libadwaita bubble with a GNOME-style interface.
- Text commands and microphone input through the same backend.
- Mistral 5 Nano planner support through Mistral's OpenAI-compatible API.
- Mistral Voxtral speech-to-text support.
- Explicit consent before screen, text, or audio is shared.
- Dry-run by default; the existing Freefall safety gate remains in place.
- AppImage packaging and a GNOME custom keyboard shortcut.

## Architecture

Waymoon's bubble is a frontend, not a second automation engine. Text and
transcribed speech are passed to the existing Freefall brain and native Linux
client. Screen capture, accessibility, input injection, consent, and safety
checks therefore remain in the original backend.

```text
GTK bubble ── text ───────────────┐
                                  ├──> Freefall brain / Linux client
Microphone ── Mistral Voxtral ────┘
```

The current Linux backend supports dry-run, background, and guide modes.
Background mode requires a target application. The shared headless client
refuses Drive mode.

## Requirements

- Linux x86_64 with GNOME on X11 or Wayland.
- System Python with PyGObject, GTK4, and libadwaita.
- PipeWire for Wayland screen capture.
- `parec` and `pactl` for microphone capture and source selection.
- A Mistral API key for the planner and speech transcription.

The AppImage bundles the Freefall brain, its Python runtime, and the native
Linux client. The GTK bubble uses the host GNOME Python/GI stack.

## Build

```bash
clients/linux/packaging/build-appimage.sh --waymoon
# Equivalent: make appimage-linux
```

The result is:

```text
.scratch/appimage/Waymoon-x86_64.AppImage
```

Run the bubble directly:

```bash
.scratch/appimage/Waymoon-x86_64.AppImage bubble
```

For an offline test with a simulated screen:

```bash
FREEFALL_PROVIDER=fake:demo .scratch/appimage/Waymoon-x86_64.AppImage bubble --fake
```

## Install and keyboard shortcut

```bash
bash waymoon/packaging/install-waymoon.sh .scratch/appimage/Waymoon-x86_64.AppImage
```

The installer copies the AppImage to `~/.local/bin/waymoon`, installs the
desktop file and icon, and registers **Ctrl+Alt+Space** as a custom GNOME
shortcut. It changes user GNOME settings and does not replace unrelated
shortcuts.

## Mistral configuration

The bubble reads `MISTRAL_API_KEY` at runtime; it never writes the key to a
config file. The planner uses:

```text
openai-compatible:mistral-5-nano
https://api.mistral.ai/openai/v1
```

Speech transcription uses `voxtral-mini-latest` at:

```text
https://api.mistral.ai/v1/audio/transcriptions
```

The existing backend configuration remains in
`~/.config/freefall/config.toml` for compatibility with the Freefall engine.

Microphone capture prefers a real input source over a `.monitor` source. Set
`WAYMOON_AUDIO_SOURCE` to select a specific PulseAudio/PipeWire source;
`FREEFALL_AUDIO_SOURCE` remains supported as a legacy fallback.

## Development and tests

```bash
python3 waymoon/bubble.py --app-run "$HOME/.local/bin/waymoon"
PYTHONPATH=waymoon python3 -m unittest discover -s waymoon/tests -v
# Equivalent: make test-waymoon
uvx --from ruff ruff check waymoon
```

## Attribution and license

Waymoon is a rebranded fork of **Freefall v0.3.0**. The backend and native
Linux client are derived from Freefall, copyright Freefall contributors.
Waymoon frontend changes are copyright Waymoon contributors.

Both portions are provided under the MIT license. See `LICENSE`, `NOTICE.md`,
and the preserved upstream documentation in `docs/upstream-freefall.md`.
