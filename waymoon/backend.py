"""Build safe requests for the existing Freefall Linux client.

The Waymoon bubble is only a front end.  The original AppRun/native client remains
responsible for screen capture, input injection, consent and the safety gate.
"""

from __future__ import annotations

from dataclasses import dataclass


MODES = ("dry-run", "background", "guide", "drive")


class RequestError(ValueError):
    """A request cannot be sent to the Linux client."""


@dataclass(frozen=True)
class BubbleRequest:
    text: str
    mode: str = "dry-run"
    private: str | None = None
    screen_consent: bool = False
    fake: bool = False
    brain_url: str | None = None
    max_width: int | None = None

    def command(self, app_run: str) -> list[str]:
        text = self.text.strip()
        if not text:
            raise RequestError("Type or record a command.")
        if self.mode not in MODES:
            raise RequestError("This mode is not supported by the Linux client.")
        # The shared headless client explicitly refuses Drive.  Do not hide
        # that limitation behind a GUI button.
        if self.mode == "drive":
            raise RequestError("Drive mode is not supported by the Linux client.")
        private = (self.private or "").strip()
        if self.mode == "background" and not private:
            raise RequestError("Background mode requires an application name.")
        if not self.screen_consent:
            raise RequestError("Grant screen and text sharing consent in Settings first.")
        if self.max_width is not None and not 320 <= self.max_width <= 7680:
            raise RequestError("Screenshot width must be between 320 and 7680 pixels.")

        command = [app_run]
        if self.brain_url:
            command.extend(["--brain", self.brain_url])
        command.extend(["--text", text, "--mode", self.mode])
        if private:
            command.extend(["--private", private])
        if self.max_width is not None:
            command.extend(["--max-width", str(self.max_width)])
        if self.fake:
            command.append("--fake")
        # The Waymoon bubble displays the disclosure and obtains consent in its own
        # UI.  Only then may it tell the terminal client not to ask again.
        command.append("--yes")
        return command
