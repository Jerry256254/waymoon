#!/usr/bin/env python3
"""Waymoon's compact GNOME speech-and-text bar."""

from __future__ import annotations

import argparse
import copy
import os
import shutil
import subprocess
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, Pango, Gtk  # noqa: E402

try:
    gi.require_version("Gtk4LayerShell", "1.0")
    from gi.repository import Gtk4LayerShell  # noqa: E402
except (ImportError, ValueError):
    Gtk4LayerShell = None  # type: ignore[assignment]

from audio import RATE, AudioError, Recorder  # noqa: E402
from backend import BubbleRequest, RequestError  # noqa: E402
import keyring  # noqa: E402
from mistral_stt import MistralSTTError, SpeechToText  # noqa: E402
from settings import SettingsStore, stt_state, voice_privacy_allowed, voice_privacy_snapshot  # noqa: E402
from settings_window import SettingsWindow  # noqa: E402


def _layer_shell_supported() -> bool:
    if Gtk4LayerShell is None or "gnome" in os.environ.get("XDG_CURRENT_DESKTOP", "").lower():
        return False
    try:
        return bool(Gtk4LayerShell.is_supported())
    except (TypeError, ValueError):
        return False


def _is_minimized(window: Gtk.Window) -> bool:
    surface = window.get_surface()
    return surface is not None and bool(surface.get_state() & Gdk.ToplevelState.MINIMIZED)


def _icon_label_button(icon: str, label: str) -> tuple[Gtk.Button, Gtk.Label]:
    button = Gtk.Button()
    box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
    box.append(Gtk.Image.new_from_icon_name(icon))
    text = Gtk.Label(label=label)
    box.append(text)
    button.set_child(box)
    return button, text


class BubbleWindow(Adw.ApplicationWindow):
    def __init__(self, application: Adw.Application, app_run: str, fake: bool, store: SettingsStore) -> None:
        super().__init__(application=application)
        self.app_run = app_run
        self.fake = fake
        self.store = store
        self._process: subprocess.Popen[str] | None = None
        self._reader: threading.Thread | None = None
        self._recorder: Recorder | None = None
        self._recording = False
        self._recording_timer: int | None = None
        self._status_timer: int | None = None
        self._voice_settings: dict | None = None
        self._settings: SettingsWindow | None = None
        self.output_buffer = Gtk.TextBuffer()

        self.set_title("Waymoon")
        self.set_default_size(980, 76)
        self.set_size_request(320, 76)
        self.set_resizable(True)
        self.set_decorated(False)
        self.set_hide_on_close(True)
        self.add_css_class("waymoon-window")
        self._setup_layer_shell()
        self._install_bubble_style()

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        content.add_css_class("waymoon-content")
        content.set_halign(Gtk.Align.FILL)
        self.set_content(content)
        self.status = Gtk.Label()
        self.status.set_visible(False)
        self.status.set_halign(Gtk.Align.START)
        self.status.set_hexpand(True)
        self.status.set_xalign(0.0)
        self.status.set_ellipsize(Pango.EllipsizeMode.END)
        self.status.set_max_width_chars(110)
        self.status.add_css_class("waymoon-status")
        content.append(self.status)

        self.bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        bar = self.bar
        for margin in ("top", "bottom"):
            getattr(bar, f"set_margin_{margin}")(10)
        for margin in ("start", "end"):
            getattr(bar, f"set_margin_{margin}")(12)
        bar.add_css_class("waymoon-bar")
        bar.set_halign(Gtk.Align.FILL)
        bar.set_hexpand(True)
        content.append(bar)

        self.drag_handle = Gtk.Button.new_from_icon_name("list-drag-handle-symbolic")
        self.drag_handle.set_has_frame(False)
        self.drag_handle.set_tooltip_text("Drag to move Waymoon")
        self.drag_handle.add_css_class("waymoon-icon-button")
        self._move_gesture = Gtk.GestureClick.new()
        self._move_gesture.set_button(Gdk.BUTTON_PRIMARY)
        self._move_gesture.connect("pressed", self._start_window_move)
        self.drag_handle.add_controller(self._move_gesture)
        bar.append(self.drag_handle)

        self.entry = Gtk.Entry()
        self.entry.set_hexpand(True)
        self.entry.set_placeholder_text("Type a command or ask Waymoon…")
        self.entry.set_activates_default(True)
        self.entry.connect("activate", self.on_send)
        self.entry.add_css_class("waymoon-input")
        bar.append(self.entry)

        self.mic_button, self.mic_label = _icon_label_button("audio-input-microphone-symbolic", "Speak")
        self.mic_button.set_tooltip_text("Speak a command")
        self.mic_button.connect("clicked", self.on_mic)
        bar.append(self.mic_button)

        self.send_button, self.send_label = _icon_label_button("go-jump-symbolic", "Send")
        self.send_button.add_css_class("suggested-action")
        self.send_button.set_tooltip_text("Send command")
        self.send_button.connect("clicked", self.on_send)
        bar.append(self.send_button)
        self.set_default_widget(self.send_button)

        self.minimize_button = Gtk.Button.new_from_icon_name("window-minimize-symbolic")
        self.minimize_button.set_has_frame(False)
        self.minimize_button.set_tooltip_text("Minimize Waymoon to the background")
        self.minimize_button.add_css_class("waymoon-icon-button")
        self.minimize_button.connect("clicked", self.on_minimize)
        bar.append(self.minimize_button)

        self.settings_button, _ = _icon_label_button("emblem-system-symbolic", "Settings")
        self.settings_button.set_tooltip_text("Open Waymoon settings")
        self.settings_button.connect("clicked", self.open_settings)
        bar.append(self.settings_button)

        self.connect("close-request", self.on_close)

    def _start_window_move(self, gesture: Gtk.GestureClick, _n_press: int, x: float, y: float) -> None:
        surface = self.get_surface()
        device = gesture.get_current_event_device()
        if surface is None or device is None:
            return
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        Gdk.Toplevel.begin_move(
            surface,
            device,
            gesture.get_current_button(),
            x,
            y,
            gesture.get_current_event_time(),
        )

    def on_minimize(self, *_args: object) -> None:
        self.set_status("")
        self.hide()

    def _setup_layer_shell(self) -> None:
        if not _layer_shell_supported():
            return
        Gtk4LayerShell.init_for_window(self)
        Gtk4LayerShell.set_namespace("waymoon")
        Gtk4LayerShell.set_layer(Gtk4LayerShell.Layer.OVERLAY)
        for edge in (Gtk4LayerShell.Edge.LEFT, Gtk4LayerShell.Edge.RIGHT, Gtk4LayerShell.Edge.BOTTOM):
            Gtk4LayerShell.set_anchor(self, edge, True)
        Gtk4LayerShell.set_margin(self, Gtk4LayerShell.Edge.LEFT, 24)
        Gtk4LayerShell.set_margin(self, Gtk4LayerShell.Edge.RIGHT, 24)
        Gtk4LayerShell.set_margin(self, Gtk4LayerShell.Edge.BOTTOM, 18)
        Gtk4LayerShell.set_exclusive_zone(self, -1)
        Gtk4LayerShell.set_keyboard_mode(self, Gtk4LayerShell.KeyboardMode.ON_DEMAND)

    def _install_bubble_style(self) -> None:
        display = Gdk.Display.get_default()
        if display is None:
            return
        provider = Gtk.CssProvider()
        provider.load_from_data(
            b"""
            window.waymoon-window,
            window.waymoon-window > *,
            .waymoon-content {
              background-color: transparent;
              background-image: none;
              border: none;
              box-shadow: none;
            }
            .waymoon-bar {
              background: alpha(@theme_bg_color, 0.84);
              background-image: none;
              border: none;
              border-radius: 18px;
              box-shadow: none;
            }
            .waymoon-bar button {
              border-radius: 12px;
              box-shadow: none;
            }
            .waymoon-icon-button {
              min-width: 32px;
              min-height: 32px;
              padding: 6px;
              border: none;
            }
            .waymoon-status {
              background: alpha(@theme_bg_color, 0.92);
              border: none;
              border-radius: 12px;
              box-shadow: none;
              margin: 0 10px;
              padding: 6px 10px;
            }
            .waymoon-input {
              min-height: 38px;
              border-radius: 12px;
              box-shadow: none;
            }
            """
        )
        Gtk.StyleContext.add_provider_for_display(display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    def set_status(self, text: str) -> None:
        if self._status_timer is not None:
            GLib.source_remove(self._status_timer)
            self._status_timer = None
        self.status.set_text(text)
        self.status.set_tooltip_text(text)
        self.status.set_visible(bool(text))
        if text:
            self._status_timer = GLib.timeout_add_seconds(6, self._expire_status)

    def _expire_status(self) -> bool:
        self._status_timer = None
        self.status.set_visible(False)
        return False

    def append_output(self, text: str) -> None:
        self.output_buffer.insert(self.output_buffer.get_end_iter(), text)

    def on_send(self, *_args: object) -> None:
        if self._process is not None:
            self.on_stop()
        else:
            self.submit(self.entry.get_text())

    def submit(self, text: str, *, voice_settings: dict | None = None) -> None:
        if self._process is not None:
            self.set_status("Wait for the previous command to finish or click Stop.")
            return
        if voice_settings is not None and not voice_privacy_allowed(self.store.data, voice_settings, fake=self.fake):
            self.set_status("Privacy settings changed during recording; the command was not sent.")
            return
        mode = self.store.data["mode"]
        capture = self.store.data["capture"]
        port = self.store.data["brain_port"]
        request = BubbleRequest(
            text=text,
            mode=mode,
            private=self.store.data["background_target"] if mode == "background" else None,
            screen_consent=self.store.data["screen_consent"],
            fake=self.fake,
            brain_url=f"ws://127.0.0.1:{port}/v1/session",
            max_width=int(capture["max_edge"]),
        )
        if not self.store.data["screen_consent"]:
            self.set_status("Allow screen and text sharing in Settings first.")
            self.open_settings(0)
            return
        try:
            command = request.command(self.app_run)
            env = self.store.backend_environment(fake=self.fake)
        except (RequestError, ValueError, OSError, keyring.KeyringError) as exc:
            self.set_status(str(exc))
            return
        self.start_backend(command, text, env, mode=mode)

    def start_backend(self, command: list[str], text: str, env: dict[str, str], *, mode: str = "dry-run") -> None:
        try:
            process = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                env=env,
            )
        except OSError as exc:
            self.set_status(f"Waymoon could not start the backend: {exc}")
            return
        self._process = process
        self.append_output(f"> {text}\n")
        mode_label = {"background": "Background", "guide": "Guide"}.get(mode)
        self.set_status(f"{mode_label} mode · Waymoon is working…" if mode_label else "Waymoon is working…")
        self.send_label.set_text("Stop")
        self.send_button.set_tooltip_text("Stop the current command")
        self.mic_button.set_sensitive(False)
        self._reader = threading.Thread(target=self.read_backend, args=(process,), name="waymoon-backend", daemon=True)
        self._reader.start()

    def read_backend(self, process: subprocess.Popen[str]) -> None:
        if process.stdout is not None:
            for line in process.stdout:
                GLib.idle_add(self.append_output, line)
        returncode = process.wait()
        GLib.idle_add(self.backend_finished, process, returncode)

    def backend_finished(self, process: subprocess.Popen[str], returncode: int) -> None:
        if self._process is not process:
            return
        self._process = None
        self.send_label.set_text("Send")
        self.send_button.set_tooltip_text("Send command")
        self.mic_button.set_sensitive(True)
        self.set_status(
            "Done." if returncode == 0 else f"Waymoon exited with an error ({returncode}). See Settings → Activity."
        )

    def on_stop(self, *_args: object) -> None:
        if self._process is not None:
            self.set_status("Stopping Waymoon…")
            self._process.terminate()

    def _set_voice_locked(self, locked: bool) -> None:
        for widget in (self.entry, self.send_button, self.settings_button):
            widget.set_sensitive(not locked)
        if self._settings is not None:
            self._settings.set_locked(locked)

    def on_mic(self, *_args: object) -> None:
        if self._recording:
            self.stop_recording()
            return
        if self._process is not None or self._voice_settings is not None:
            self.set_status("Wait for the current command or transcription to finish.")
            return
        snapshot = copy.deepcopy(self.store.data)
        privacy = voice_privacy_snapshot(snapshot, fake=self.fake)
        speech = stt_state(snapshot)
        if speech["provider"] == "off":
            self.set_status("Choose a speech provider in Settings first.")
            self.open_settings(1)
            return
        if not privacy[2] or not privacy[3]:
            self.set_status("Grant planner and audio sharing consent in Settings.")
            self.open_settings(1)
            return
        recorder = Recorder()
        try:
            recorder.start()
        except AudioError as exc:
            self.set_status(str(exc))
            return
        self._recorder = recorder
        self._voice_settings = snapshot
        self._recording = True
        self._set_voice_locked(True)
        self.mic_label.set_text("Stop rec")
        self.set_status("Recording… Click Stop rec when finished.")
        self._recording_timer = GLib.timeout_add_seconds(60, self.recording_timeout)

    def recording_timeout(self) -> bool:
        self._recording_timer = None
        if self._recording:
            self.stop_recording()
        return False

    def stop_recording(self) -> None:
        if self._recorder is None:
            return
        recorder = self._recorder
        snapshot = self._voice_settings
        self._recorder = None
        self._recording = False
        if self._recording_timer is not None:
            GLib.source_remove(self._recording_timer)
            self._recording_timer = None
        self.mic_label.set_text("Speak")
        self.mic_button.set_sensitive(False)
        if snapshot is None:
            recorder.cancel()
            self._set_voice_locked(False)
            self.mic_button.set_sensitive(True)
            self.set_status("Recording state was lost; no audio was sent.")
            return
        self.set_status("Transcribing speech…")
        threading.Thread(
            target=self.voice_worker, args=(recorder, snapshot), name="waymoon-speech", daemon=True
        ).start()

    def voice_worker(self, recorder: Recorder, snapshot: dict) -> None:
        try:
            pcm = recorder.stop()
            if not voice_privacy_allowed(self.store.data, snapshot, fake=self.fake):
                raise ValueError("Privacy settings changed before transcription; audio was not sent. Please try again.")
            speech = stt_state(snapshot)
            text = SpeechToText(
                speech["provider"],
                model=speech["model"],
                base_url=speech["base_url"],
                key_env=speech["key_env"],
                language=speech["language"],
            ).transcribe_pcm(pcm, RATE)
        except (AudioError, MistralSTTError, ValueError, keyring.KeyringError) as exc:
            GLib.idle_add(self.voice_finished, "", str(exc), snapshot)
            return
        except Exception:
            GLib.idle_add(self.voice_finished, "", "Speech transcription failed. Please try again.", snapshot)
            return
        GLib.idle_add(self.voice_finished, text, "", snapshot)

    def voice_finished(self, text: str, error: str, snapshot: dict) -> None:
        self._voice_settings = None
        self._set_voice_locked(False)
        self.mic_button.set_sensitive(True)
        self.mic_label.set_text("Speak")
        if error:
            self.set_status(error)
            return
        if not voice_privacy_allowed(self.store.data, snapshot, fake=self.fake):
            self.set_status("Privacy settings changed during recording; the command was not sent.")
            return
        self.entry.set_text(text)
        self.set_status(f"Transcript: {text}")
        self.submit(text, voice_settings=snapshot)

    def open_settings(self, *_args: object) -> None:
        if self._voice_settings is not None:
            self.set_status("Settings unlock when recording and transcription finish.")
            return
        page = _args[0] if _args and isinstance(_args[0], int) else 0
        if self._settings is None:
            self._settings = SettingsWindow(
                self.store,
                self.output_buffer,
                layer_shell_available=_layer_shell_supported(),
                on_saved=self._settings_saved,
            )
            self._settings.set_transient_for(self)
        self._settings.open_page(page)

    def _settings_saved(self) -> None:
        self.set_status("Settings saved.")

    def cleanup(self) -> None:
        if self._status_timer is not None:
            GLib.source_remove(self._status_timer)
            self._status_timer = None
        if self._recorder is not None:
            self._recorder.cancel()
            self._recorder = None
        if self._process is not None:
            self._process.terminate()

    def on_close(self, *_args: object) -> bool:
        self.cleanup()
        self.hide()
        return True


class BubbleApplication(Adw.Application):
    def __init__(self, app_run: str, fake: bool, store: SettingsStore) -> None:
        super().__init__(application_id="io.github.jerry256254.Waymoon", flags=0)
        self.app_run = app_run
        self.fake = fake
        self.store = store
        self.bubble: BubbleWindow | None = None

    def do_activate(self) -> None:
        if self.bubble is None:
            self.bubble = BubbleWindow(self, self.app_run, self.fake, self.store)
        if self.bubble.get_visible() and self.bubble.get_mapped() and not _is_minimized(self.bubble):
            self.bubble.hide()
        else:
            unminimize = getattr(self.bubble, "unminimize", None)
            if unminimize is not None:
                unminimize()
            self.bubble.present()
            self.bubble.entry.grab_focus()

    def do_shutdown(self) -> None:
        if self.bubble is not None:
            self.bubble.cleanup()
        Adw.Application.do_shutdown(self)


def main() -> int:
    parser = argparse.ArgumentParser(description="Waymoon compact GNOME dock")
    parser.add_argument(
        "--app-run",
        default=os.environ.get("WAYMOON_APP_RUN")
        or os.environ.get("FREEFALL_APP_RUN")
        or shutil.which("waymoon")
        or shutil.which("freefall")
        or "waymoon",
    )
    parser.add_argument("--fake", action="store_true", help="use the offline fake screen/input backend")
    args = parser.parse_args()
    try:
        store = SettingsStore()
    except (OSError, ValueError) as exc:
        parser.exit(2, f"Waymoon could not load its settings: {exc}\n")
    Adw.init()
    app = BubbleApplication(args.app_run, args.fake, store)
    return app.run([])


if __name__ == "__main__":
    raise SystemExit(main())
