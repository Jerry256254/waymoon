#!/usr/bin/env python3
"""Waymoon bubble: speak or type into the existing Freefall client."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, Gtk  # noqa: E402

from audio import RATE, AudioError, Recorder  # noqa: E402
from backend import BubbleRequest, RequestError  # noqa: E402
from mistral_stt import MistralSTT, MistralSTTError  # noqa: E402


MODES = ("dry-run", "background", "guide")


class BubbleWindow(Adw.ApplicationWindow):
    def __init__(self, application: Adw.Application, app_run: str, fake: bool) -> None:
        super().__init__(application=application)
        self.app_run = app_run
        self.fake = fake
        self._process: subprocess.Popen[str] | None = None
        self._reader: threading.Thread | None = None
        self._recorder: Recorder | None = None
        self._recording = False
        self._recording_timer: int | None = None
        self._closing = False

        self.set_title("Waymoon")
        self.set_default_size(440, 430)
        self.set_resizable(False)
        self.set_decorated(False)
        self.add_css_class("waymoon-bubble")
        self._install_bubble_style()

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        for margin in ("top", "bottom", "start", "end"):
            getattr(content, f"set_margin_{margin}")(18)
        self.set_content(content)

        title = Gtk.Label(label="Waymoon")
        title.set_xalign(0)
        title.add_css_class("title-2")
        content.append(title)

        self.status = Gtk.Label(label="Type a command or use the microphone.")
        self.status.set_xalign(0)
        self.status.set_wrap(True)
        self.status.set_max_width_chars(48)
        content.append(self.status)

        self.entry = Gtk.Entry()
        self.entry.set_placeholder_text("Type a command…")
        self.entry.set_activates_default(True)
        self.entry.connect("activate", self.on_send)
        content.append(self.entry)

        self.mode = Gtk.DropDown.new_from_strings(["Dry run", "Background", "Guide"])
        self.mode.set_selected(0)
        self.mode.connect("notify::selected", self.on_mode_changed)
        content.append(self.mode)

        self.target = Gtk.Entry()
        self.target.set_placeholder_text("App name for Background")
        self.target.set_visible(False)
        content.append(self.target)

        self.screen_consent = Gtk.CheckButton.new_with_label("I allow screen and text sharing with the Mistral API")
        content.append(self.screen_consent)
        self.audio_consent = Gtk.CheckButton.new_with_label(
            "I allow audio to be sent to the Mistral API for transcription"
        )
        content.append(self.audio_consent)

        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.mic_button = Gtk.Button.new_with_label("● Speak")
        self.mic_button.connect("clicked", self.on_mic)
        buttons.append(self.mic_button)
        self.send_button = Gtk.Button.new_with_label("Send")
        self.send_button.add_css_class("suggested-action")
        self.send_button.connect("clicked", self.on_send)
        buttons.append(self.send_button)
        self.stop_button = Gtk.Button.new_with_label("Stop")
        self.stop_button.set_sensitive(False)
        self.stop_button.connect("clicked", self.on_stop)
        buttons.append(self.stop_button)
        content.append(buttons)
        self.set_default_widget(self.send_button)

        self.output = Gtk.TextView()
        self.output.set_editable(False)
        self.output.set_cursor_visible(False)
        self.output.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.output.set_monospace(True)
        scroll = Gtk.ScrolledWindow()
        scroll.set_child(self.output)
        scroll.set_min_content_height(105)
        scroll.set_vexpand(True)
        content.append(scroll)

        self.connect("close-request", self.on_close)

    def _install_bubble_style(self) -> None:
        display = Gdk.Display.get_default()
        if display is None:
            return
        provider = Gtk.CssProvider()
        provider.load_from_data(b".waymoon-bubble { background: alpha(@theme_bg_color, 0.97); border-radius: 24px; }")
        Gtk.StyleContext.add_provider_for_display(display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    def set_status(self, text: str) -> None:
        self.status.set_text(text)

    def append_output(self, text: str) -> None:
        buffer = self.output.get_buffer()
        buffer.insert(buffer.get_end_iter(), text)

    def on_mode_changed(self, *_args: object) -> None:
        selected = self.mode.get_selected()
        self.target.set_visible(selected == 1)

    def on_send(self, *_args: object) -> None:
        self.submit(self.entry.get_text())

    def submit(self, text: str) -> None:
        if self._process is not None:
            self.set_status("Wait for the previous command to finish or click Stop.")
            return
        selected = self.mode.get_selected()
        mode = MODES[selected] if selected < len(MODES) else "dry-run"
        request = BubbleRequest(
            text=text,
            mode=mode,
            private=self.target.get_text() if mode == "background" else None,
            screen_consent=self.screen_consent.get_active(),
            fake=self.fake,
        )
        try:
            command = request.command(self.app_run)
        except RequestError as exc:
            self.set_status(str(exc))
            return
        self.start_backend(command, text)

    def start_backend(self, command: list[str], text: str) -> None:
        try:
            process = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                env=os.environ.copy(),
            )
        except OSError as exc:
            self.set_status(f"Waymoon could not start the backend: {exc}")
            return
        self._process = process
        self.append_output(f"> {text}\n")
        self.set_status("Waymoon is working…")
        self.send_button.set_sensitive(False)
        self.mic_button.set_sensitive(False)
        self.stop_button.set_sensitive(True)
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
        self.send_button.set_sensitive(True)
        self.mic_button.set_sensitive(True)
        self.stop_button.set_sensitive(False)
        self.set_status("Done." if returncode == 0 else f"Waymoon exited with an error ({returncode}).")

    def on_stop(self, *_args: object) -> None:
        if self._process is not None:
            self.set_status("Stopping Waymoon…")
            self._process.terminate()

    def on_mic(self, *_args: object) -> None:
        if self._recording:
            self.stop_recording()
            return
        if not self.screen_consent.get_active() or not self.audio_consent.get_active():
            self.set_status("Grant both consents above to use voice input.")
            return
        recorder = Recorder()
        try:
            recorder.start()
        except AudioError as exc:
            self.set_status(str(exc))
            return
        self._recorder = recorder
        self._recording = True
        self.mic_button.set_label("■ Stop recording")
        self.set_status("Recording… Click to stop and transcribe.")
        self._recording_timer = GLib.timeout_add_seconds(60, self.recording_timeout)

    def recording_timeout(self) -> bool:
        if self._recording:
            self.stop_recording()
        return False

    def stop_recording(self) -> None:
        if self._recorder is None:
            return
        recorder = self._recorder
        self._recorder = None
        self._recording = False
        if self._recording_timer is not None:
            GLib.source_remove(self._recording_timer)
            self._recording_timer = None
        self.mic_button.set_label("● Speak")
        self.mic_button.set_sensitive(False)
        self.set_status("Transcribing speech…")
        threading.Thread(target=self.voice_worker, args=(recorder,), daemon=True).start()

    def voice_worker(self, recorder: Recorder) -> None:
        try:
            pcm = recorder.stop()
            text = MistralSTT().transcribe_pcm(pcm, RATE)
        except (AudioError, MistralSTTError, ValueError) as exc:
            GLib.idle_add(self.voice_finished, "", str(exc))
            return
        except Exception:
            GLib.idle_add(self.voice_finished, "", "Speech transcription failed. Please try again.")
            return
        GLib.idle_add(self.voice_finished, text, "")

    def voice_finished(self, text: str, error: str) -> None:
        self.mic_button.set_sensitive(True)
        if error:
            self.set_status(error)
            return
        self.entry.set_text(text)
        self.set_status(f"Transcript: {text}")
        # The user explicitly stopped the recording and granted audio consent;
        # send the transcript through the same backend as typed text.
        self.submit(text)

    def on_close(self, *_args: object) -> bool:
        self._closing = True
        if self._recorder is not None:
            self._recorder.cancel()
            self._recorder = None
        if self._process is not None:
            self._process.terminate()
        return False


class BubbleApplication(Adw.Application):
    def __init__(self, app_run: str, fake: bool) -> None:
        super().__init__(
            application_id="io.github.jerry256254.Waymoon",
            flags=0,
        )
        self.app_run = app_run
        self.fake = fake
        self.bubble: BubbleWindow | None = None

    def do_activate(self) -> None:
        if self.bubble is None:
            self.bubble = BubbleWindow(self, self.app_run, self.fake)
        self.bubble.present()


def main() -> int:
    parser = argparse.ArgumentParser(description="Waymoon bubble")
    parser.add_argument(
        "--app-run",
        default=os.environ.get("WAYMOON_APP_RUN")
        or os.environ.get("FREEFALL_APP_RUN")
        or shutil.which("waymoon")
        or shutil.which("freefall")
        or "waymoon",
    )
    parser.add_argument("--fake", action="store_true", help="use the fake screen/input backend")
    args = parser.parse_args()
    Adw.init()
    app = BubbleApplication(args.app_run, args.fake)
    return app.run([])


if __name__ == "__main__":
    raise SystemExit(main())
