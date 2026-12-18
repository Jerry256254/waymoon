from __future__ import annotations

import copy
from contextlib import redirect_stderr
import io
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import bubble
from bubble import BubbleWindow
from settings import default_settings, stt_state


class VoiceWorkerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.original = default_settings()
        self.original["screen_consent"] = True
        self.original["audio_consent"] = True

    def window(self, current: dict) -> SimpleNamespace:
        return SimpleNamespace(
            store=SimpleNamespace(data=current),
            fake=False,
            voice_finished=Mock(),
        )

    @patch("bubble.GLib.idle_add")
    @patch("bubble.SpeechToText")
    def test_changed_recipient_stops_before_transcription(self, speech_class: Mock, idle_add: Mock) -> None:
        current = copy.deepcopy(self.original)
        current["stt"]["base_url"] = "https://example.com/v1"
        window = self.window(current)
        recorder = Mock()
        recorder.stop.return_value = b"pcm"

        BubbleWindow.voice_worker(window, recorder, self.original)

        speech_class.assert_not_called()
        args = idle_add.call_args.args
        self.assertIs(args[0], window.voice_finished)
        self.assertIn("audio was not sent", args[2])
        self.assertIs(args[3], self.original)

    @patch("bubble.GLib.idle_add")
    @patch("bubble.SpeechToText")
    def test_transcription_uses_the_recording_snapshot(self, speech_class: Mock, idle_add: Mock) -> None:
        current = copy.deepcopy(self.original)
        window = self.window(current)
        recorder = Mock()
        recorder.stop.return_value = b"pcm"
        speech_class.return_value.transcribe_pcm.return_value = "hello"
        speech = stt_state(self.original)

        BubbleWindow.voice_worker(window, recorder, self.original)

        speech_class.assert_called_once_with(
            speech["provider"],
            model=speech["model"],
            base_url=speech["base_url"],
            key_env=speech["key_env"],
            language=speech["language"],
        )
        speech_class.return_value.transcribe_pcm.assert_called_once()
        self.assertEqual(idle_add.call_args.args[1:3], ("hello", ""))


class VoiceFinishedTests(unittest.TestCase):
    def setUp(self) -> None:
        self.original = default_settings()
        self.original["screen_consent"] = True
        self.original["audio_consent"] = True

    def window(self, current: dict) -> SimpleNamespace:
        return SimpleNamespace(
            store=SimpleNamespace(data=current),
            fake=False,
            _voice_settings=self.original,
            _set_voice_locked=Mock(),
            mic_button=Mock(),
            mic_label=Mock(),
            entry=Mock(),
            set_status=Mock(),
            submit=Mock(),
        )

    def test_changed_planner_blocks_command_handoff(self) -> None:
        current = copy.deepcopy(self.original)
        current["providers"]["mistral"]["model"] = "another-model"
        window = self.window(current)

        BubbleWindow.voice_finished(window, "hello", "", self.original)

        window.submit.assert_not_called()
        self.assertIn("command was not sent", window.set_status.call_args.args[0])
        window._set_voice_locked.assert_called_once_with(False)

    def test_unchanged_privacy_hands_the_snapshot_to_submit(self) -> None:
        current = copy.deepcopy(self.original)
        window = self.window(current)

        BubbleWindow.voice_finished(window, "hello", "", self.original)

        window.submit.assert_called_once_with("hello", voice_settings=self.original)
        self.assertIsNone(window._voice_settings)


class SettingsStartupTests(unittest.TestCase):
    def test_invalid_settings_exit_cleanly_before_gtk_starts(self) -> None:
        error = io.StringIO()
        with (
            patch("bubble.SettingsStore", side_effect=ValueError("Unknown Waymoon mode")),
            patch("bubble.Adw.init") as adw_init,
            patch("sys.argv", ["waymoon"]),
            redirect_stderr(error),
        ):
            with self.assertRaises(SystemExit) as caught:
                bubble.main()
        self.assertEqual(caught.exception.code, 2)
        self.assertIn("Waymoon could not load its settings: Unknown Waymoon mode", error.getvalue())
        adw_init.assert_not_called()


if __name__ == "__main__":
    unittest.main()
