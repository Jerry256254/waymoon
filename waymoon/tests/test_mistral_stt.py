from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import unittest
from unittest.mock import patch

from mistral_stt import MistralSTT, MistralSTTError, SpeechToText, pcm_to_wav


class FakeResponse:
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self) -> bytes:
        return b'{"text":"  hello  "}'


class FakeDeepgramResponse(FakeResponse):
    def read(self) -> bytes:
        return b'{"results":{"channels":[{"alternatives":[{"transcript":" hello deepgram "}]}]}}'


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
        with patch("mistral_stt._open", return_value=FakeResponse()) as urlopen:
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

    def test_deepgram_request_and_response(self) -> None:
        with patch("mistral_stt._open", return_value=FakeDeepgramResponse()) as urlopen:
            result = SpeechToText("deepgram", "test-key", language="en").transcribe_wav(b"\x00\x00")
        self.assertEqual(result, "hello deepgram")
        request = urlopen.call_args.args[0]
        self.assertTrue(request.full_url.startswith("https://api.deepgram.com/v1/listen?"))
        self.assertIn("model=nova-2", request.full_url)
        self.assertIn("language=en", request.full_url)
        self.assertEqual(request.data, b"\x00\x00")

    def test_custom_endpoint_allows_keyless_local_transcription(self) -> None:
        with (
            patch("mistral_stt.keyring.resolve", return_value=(None, None)),
            patch("mistral_stt._open", return_value=FakeResponse()) as urlopen,
        ):
            result = SpeechToText(
                "custom",
                model="local-stt",
                base_url="http://localhost:9000/v1",
            ).transcribe_pcm(b"\x00\x00")
        self.assertEqual(result, "hello")
        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, "http://localhost:9000/v1/audio/transcriptions")
        headers = {name.lower(): value for name, value in request.header_items()}
        self.assertNotIn("authorization", headers)

    def test_remote_cleartext_endpoint_is_refused_before_network(self) -> None:
        with patch("mistral_stt._open") as open_request:
            with self.assertRaisesRegex(MistralSTTError, "https"):
                SpeechToText("custom", "test-key", base_url="http://example.com/v1").transcribe_wav(b"\x00\x00")
        open_request.assert_not_called()

    def test_redirect_is_not_followed_and_authorization_is_not_leaked(self) -> None:
        received = []

        class QuietHandler(BaseHTTPRequestHandler):
            def log_message(self, *_args) -> None:
                return

        class TargetHandler(QuietHandler):
            def do_GET(self) -> None:
                received.append(self.headers.get("Authorization"))
                body = b'{"text":"redirect was followed"}'
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        target = ThreadingHTTPServer(("127.0.0.1", 0), TargetHandler)
        target_url = f"http://127.0.0.1:{target.server_address[1]}/v1/audio/transcriptions"

        class RedirectHandler(QuietHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                self.rfile.read(length)
                self.send_response(302)
                self.send_header("Location", target_url)
                self.end_headers()

        redirect = ThreadingHTTPServer(("127.0.0.1", 0), RedirectHandler)
        threads = [
            threading.Thread(target=target.serve_forever, daemon=True),
            threading.Thread(target=redirect.serve_forever, daemon=True),
        ]
        for thread in threads:
            thread.start()
        try:
            with self.assertRaisesRegex(MistralSTTError, "redirected"):
                SpeechToText(
                    "custom",
                    "secret-key-123",
                    base_url=f"http://127.0.0.1:{redirect.server_address[1]}/v1",
                ).transcribe_wav(b"\x00\x00")
            self.assertEqual(received, [])
        finally:
            redirect.shutdown()
            target.shutdown()
            redirect.server_close()
            target.server_close()
            for thread in threads:
                thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
