# Waymoon GNOME frontend

Waymoon is an experimental GTK4/libadwaita frontend for speaking or typing
commands into the Freefall-compatible backend. The frontend, icon, packaging,
and documentation use the Waymoon name; the underlying engine retains its
Freefall attribution.

## Compact desktop bar

The main window is a rounded, translucent bar positioned at the bottom of a
GNOME monitor by the included Waymoon GNOME Shell extension. On desktops that
support wlr-layer-shell, `gtk4-layer-shell` is used as a fallback. It contains only:

- a drag handle;
- the command input;
- Speak / Stop recording;
- Send / Stop;
- Minimize to the background; and
- Settings.

The default mode is **Settings → Capture → Default mode**, not a bar control.
Backend output is in **Settings → Activity**. Provider, model, privacy,
speech, capture, and multimedia settings are in the separate Settings window.
The shortcut toggles the bar, restores a minimized window, and does not start a
second copy. Status messages are left-aligned and transient.

GTK CSS does not implement compositor blur. For a real blur behind the bar,
install and enable [Blur My Shell](https://github.com/aunetx/blur-my-shell),
then run the installer with `--blur` or use **Settings → About → Set up blur
for Waymoon**. Waymoon adds only the `title:Waymoon` rule, preserves unrelated
rules, and writes a backup before changing settings. It refuses to enable
blur globally when `enable-all` would affect every application.

Install the GNOME bottom-bar integration explicitly:

```bash
.scratch/appimage/Waymoon-x86_64.AppImage extension
```

The extension keeps the dock above other windows. Dragging with the handle
switches that window to manual positioning so the extension does not fight the
move; mapping it again or entering another monitor restores the bottom dock.

**GNOME Shell 50 requires one sign-out/sign-in after installing or updating
the extension.** It cannot load new extension files into an already running
Wayland session. Without the extension (or layer shell on a supporting
desktop), the bar still works, but the compositor may not place it at the
bottom. Without Blur My Shell it is translucent but not blurred.

## Run from a checkout

```bash
python3 waymoon/bubble.py --app-run "$HOME/.local/bin/waymoon"
```

For an offline test with a simulated screen and model:

```bash
python3 waymoon/bubble.py --app-run "$HOME/.local/bin/waymoon" --fake
```

`--fake` generates an offline `fake:demo` backend config; it does not contact
the selected hosted provider.

## Providers and model catalog

Settings provides Mistral, OpenAI, Anthropic, Gemini, OpenRouter, DeepSeek,
Vercel AI Gateway, Ollama, LM Studio, vLLM, an OpenAI-compatible custom URL,
and the offline demo. Every model ID remains editable, so a newly released
model does not require a Waymoon update.

The model picker fetches the provider's model list and shows advertised
vision, tools, audio, reasoning, and context capabilities. Generic/custom
endpoints may not advertise capabilities; these are shown as unknown rather
than guessed. Recommended defaults come from the provider definition, while
the backend retains its own provider-specific reasoning behavior.

Catalogs are cached for 24 hours under `~/.cache/waymoon`. Custom base URLs
have isolated cache entries. A stale cache remains usable when the network is
unavailable. Cache files contain model metadata only, never API keys.

Reasoning effort is editable only where the backend supports the setting.
For providers with automatic reasoning handling, the UI says so instead of
pretending that a generic effort switch changes their requests.

## API keys and privacy

Waymoon reads a key from its environment variable first and then from GNOME
Keyring. **Settings → Provider/Speech** can save a key with `secret-tool`;
the secret is passed over stdin and never appears in command arguments,
`settings.json`, `backend.toml`, model caches, or logs.

Configuration is stored in:

```text
~/.config/waymoon/settings.json
~/.config/waymoon/backend.toml
```

The TOML file contains only the selected provider, model, endpoints,
multimedia parameters, and environment-variable names. Waymoon starts its
brain on dedicated loopback port `8766` by default, so an existing Freefall
brain on port `8765` cannot silently override the selected Waymoon provider.

Screen/text and audio consent are separate and reset when the recipient
changes. Speech transcription supports Mistral Voxtral, OpenAI, Deepgram, a
custom transcription endpoint, or Off. Microphone capture still requires
`parec` and `pactl`; `WAYMOON_AUDIO_SOURCE` selects a specific input source.

## Build the AppImage

```bash
clients/linux/packaging/build-appimage.sh --waymoon
```

The result is `.scratch/appimage/Waymoon-x86_64.AppImage`. Start the bar with:

```bash
.scratch/appimage/Waymoon-x86_64.AppImage bubble
```

The AppImage bundles the backend, its Python runtime, and the native Linux
client. The frontend uses the host Python with PyGObject, GTK4, libadwaita,
and optionally Gtk4LayerShell. Microphone capture requires PulseAudio/PipeWire
compatibility.

Dry-run is the default. Background mode requires a target application, and
the shared headless client refuses Drive mode.

## Install and shortcut

```bash
bash waymoon/packaging/install-waymoon.sh .scratch/appimage/Waymoon-x86_64.AppImage
# Optional, explicitly changes Blur My Shell settings after making a backup:
bash waymoon/packaging/install-waymoon.sh --blur .scratch/appimage/Waymoon-x86_64.AppImage
```

The installer copies the AppImage to `~/.local/bin/waymoon`, installs the
desktop file and icon, and registers **Ctrl+Alt+Space**. It migrates the
earlier prototype shortcut and preserves unrelated shortcuts. Review it
before running it. Install bottom placement separately:

```bash
.scratch/appimage/Waymoon-x86_64.AppImage extension
```

## Tests

```bash
PYTHONPATH=waymoon python3 -m unittest discover -s waymoon/tests -v
uvx --from ruff ruff check waymoon
uvx --from ruff ruff format --check waymoon
```

## License and attribution

MIT. Waymoon is a rebranded fork of Freefall v0.3.0. See the root `LICENSE`,
`NOTICE.md`, and `docs/upstream-freefall.md`; upstream copyright and license
notices are preserved.
