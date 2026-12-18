from __future__ import annotations

import unittest
from unittest.mock import patch

from audio import AudioError, Recorder


class AudioSourceTests(unittest.TestCase):
    @patch("audio.shutil.which", return_value="/usr/bin/pactl")
    @patch("audio.subprocess.run")
    def test_monitor_is_not_used_as_microphone(self, run, _which) -> None:
        run.return_value.stdout = "52\talsa_output.example.monitor\tPipeWire\n"
        with self.assertRaises(AudioError):
            Recorder()._input_source()

    @patch("audio.shutil.which", return_value="/usr/bin/pactl")
    @patch("audio.subprocess.run")
    def test_real_input_is_preferred(self, run, _which) -> None:
        run.return_value.stdout = "52\talsa_output.example.monitor\tPipeWire\n53\talsa_input.example\tPipeWire\n"
        self.assertEqual(Recorder()._input_source(), "alsa_input.example")

    def test_explicit_source_wins(self) -> None:
        with patch.dict("os.environ", {"FREEFALL_AUDIO_SOURCE": "test-mic"}):
            self.assertEqual(Recorder()._input_source(), "test-mic")


if __name__ == "__main__":
    unittest.main()
