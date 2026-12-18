# Waymoon GNOME frontend

Waymoon is an experimental GTK4/libadwaita bubble for speaking or typing
commands into the Freefall-compatible backend. The frontend, icon, packaging,
and documentation use the Waymoon name; the underlying engine retains its
Freefall attribution.

## Run from a checkout

```bash
python3 waymoon/bubble.py --app-run "$HOME/.local/bin/waymoon"
```

For an offline test with a simulated screen:

```bash
FREEFALL_PROVIDER=fake:demo python3 waymoon/bubble.py \
  --app-run "$HOME/.local/bin/waymoon" --fake
```

`FREEFALL_PROVIDER` is a backend compatibility setting. Waymoon-specific
settings use `WAYMOON_APP_RUN` and `WAYMOON_AUDIO_SOURCE`; the older Freefall
variable names remain supported as fallbacks.

## Build the AppImage

```bash
clients/linux/packaging/build-appimage.sh --waymoon
```

The result is `.scratch/appimage/Waymoon-x86_64.AppImage`. Start the bubble
with:

```bash
.scratch/appimage/Waymoon-x86_64.AppImage bubble
```

The AppImage bundles the backend, its Python runtime, and the native Linux
client. The bubble uses the host Python with PyGObject, GTK4, and libadwaita.
Microphone capture requires `parec` and `pactl` from PulseAudio/PipeWire
compatibility.

Dry-run is the default. Background mode requires a target application, and
the shared headless client refuses Drive mode.

## Install and shortcut

```bash
bash waymoon/packaging/install-waymoon.sh .scratch/appimage/Waymoon-x86_64.AppImage
```

The installer:

- copies the AppImage to `~/.local/bin/waymoon`;
- installs `waymoon.desktop` and the original `waymoon.svg` icon;
- registers **Ctrl+Alt+Space** as a custom GNOME shortcut;
- migrates the earlier prototype shortcut instead of adding a duplicate; and
- moves the old prototype desktop file to a `.waymoon-backup` suffix.

The script changes user GNOME settings. Review it before running it.

## Privacy and configuration

The bubble requires explicit consent before sharing screen/text and separate
consent before sending audio for transcription. `MISTRAL_API_KEY` is read at
runtime and is never written to a config file.

The planner uses `openai-compatible:mistral-5-nano`; transcription uses
`voxtral-mini-latest`. The existing backend configuration remains in
`~/.config/freefall/config.toml` for engine compatibility.

Microphone capture prefers a real input over a `.monitor` source. Set
`WAYMOON_AUDIO_SOURCE` to choose a specific PulseAudio/PipeWire source.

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
