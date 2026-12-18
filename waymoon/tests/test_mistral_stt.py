from __future__ import annotations

import unittest
from unittest.mock import patch

from mistral_stt import MistralSTT, MistralSTTError, pcm_to_wav


class FakeResponse:
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self) -> bytes:
        return b'{"text":"  hello  "}'


class MistralSTTTests(unittest.TestCase):
    def test_pcm_to_wav(self) -> None:
        data = pcm_to_wav(b"\x01\x00\xff\xff", 16000)
        self.assertTrue(data.startswith(b"RIFF"))
        self.assertIn(b"WAVE", data)

    def test_missing_key_fails_before_network(self) -> None:
        with self.assertRaises(MistralSTTError):
            MistralSTT(api_key="").transcribe_pcm(b"\x00\x00")

    def test_empty_audio_fails_before_network(self) -> None:
        with self.assertRaises(MistralSTTError):
            MistralSTT(api_key="test").transcribe_wav(b"")

    def test_mistral_request_and_response(self) -> None:
        with patch("urllib.request.urlopen", return_value=FakeResponse()) as urlopen:
            result = MistralSTT(api_key="test-key", language="en").transcribe_pcm(b"\x00\x00")
        self.assertEqual(result, "hello")
        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.mistral.ai/v1/audio/transcriptions")
        headers = {name.lower(): value for name, value in request.header_items()}
        self.assertEqual(headers["authorization"], "Bearer test-key")
        body = request.data.decode("latin1")
        self.assertIn('name="model"', body)
        self.assertIn("voxtral-mini-latest", body)
        self.assertIn('name="language"', body)
        self.assertIn("waymoon.wav", body)


if __name__ == "__main__":
    unittest.main()
