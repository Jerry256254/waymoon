"""Microphone capture for the Waymoon bubble.

GNOME/PipeWire systems normally provide PulseAudio's `parec` compatibility
command. It records mono PCM16 directly, so no Python audio package is needed
in the AppImage. Recording starts only after the user presses the mic button.
"""

from __future__ import annotations

import os
import select
import shutil
import signal
import subprocess
import threading


RATE = 16000
CHANNELS = 1
CHUNK_BYTES = 4800  # 150 ms at 16 kHz, mono PCM16


class AudioError(RuntimeError):
    """The microphone could not be captured."""


class Recorder:
    def __init__(self) -> None:
        self.source = (os.environ.get("WAYMOON_AUDIO_SOURCE") or os.environ.get("FREEFALL_AUDIO_SOURCE", "")).strip()
        self._process: subprocess.Popen[bytes] | None = None
        self._chunks: list[bytes] = []
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._error: str | None = None

    @property
    def recording(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def _input_source(self) -> str:
        if self.source:
            return self.source
        pactl = shutil.which("pactl")
        if not pactl:
            raise AudioError("pactl is required to select a microphone; set WAYMOON_AUDIO_SOURCE.")
        try:
            result = subprocess.run(
                [pactl, "list", "short", "sources"],
                check=True,
                capture_output=True,
                text=True,
                timeout=5,
            )
        except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            raise AudioError("Could not determine the microphone input source.") from exc
        sources = []
        for line in result.stdout.splitlines():
            fields = line.split("\t")
            if len(fields) > 1 and fields[1]:
                sources.append(fields[1])
        for source in sources:
            if not source.endswith(".monitor"):
                return source
        raise AudioError(
            "No microphone input was found (only a monitor is available). "
            "Connect a microphone or set WAYMOON_AUDIO_SOURCE."
        )

    def start(self) -> None:
        if self._process is not None:
            self.cancel()
        executable = shutil.which("parec")
        if not executable:
            raise AudioError("parec is missing (PulseAudio/PipeWire). Install PulseAudio compatibility.")
        self._chunks = []
        self._error = None
        self._stop.clear()
        source = self._input_source()
        command = [executable, "--format=s16le", f"--rate={RATE}", f"--channels={CHANNELS}"]
        if source:
            command.extend(["--device", source])
        try:
            self._process = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=True,
            )
        except OSError as exc:
            raise AudioError(f"Could not open the microphone: {exc}") from exc
        self._thread = threading.Thread(target=self._read, name="waymoon-mic", daemon=True)
        self._thread.start()

    def _read(self) -> None:
        process = self._process
        if process is None or process.stdout is None:
            return
        try:
            while not self._stop.is_set():
                ready, _, _ = select.select([process.stdout], [], [], 0.1)
                if not ready:
                    if process.poll() is not None:
                        break
                    continue
                chunk = process.stdout.read1(CHUNK_BYTES)
                if not chunk:
                    break
                self._chunks.append(chunk)
        except (OSError, ValueError) as exc:
            self._error = str(exc)

    def _signal_group(self, sig: signal.Signals) -> None:
        process = self._process
        if process is None:
            return
        try:
            os.killpg(process.pid, sig)
        except (ProcessLookupError, PermissionError):
            if process.poll() is None:
                try:
                    process.send_signal(sig)
                except ProcessLookupError:
                    pass

    def _finish(self) -> None:
        process = self._process
        if process is None:
            return
        self._stop.set()
        self._signal_group(signal.SIGTERM)
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            pass
        # parec can have a child process which keeps the pipes open. Kill the
        # whole group, not just the shell which happened to be the leader.
        self._signal_group(signal.SIGKILL)
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            pass
        if self._thread is not None:
            self._thread.join(timeout=2)
        for stream in (process.stdout, process.stderr):
            if stream is not None:
                stream.close()
        self._process = None
        self._thread = None

    def stop(self) -> bytes:
        if self._process is None:
            raise AudioError("Recording was not started.")
        self._finish()
        pcm = b"".join(self._chunks)
        if not pcm:
            raise AudioError(self._error or "The microphone did not send any data.")
        return pcm

    def cancel(self) -> None:
        """Stop without turning a cancelled recording into a task."""
        self._finish()
