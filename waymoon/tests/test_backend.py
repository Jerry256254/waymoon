from __future__ import annotations

import unittest

from backend import BubbleRequest, RequestError


class BubbleRequestTests(unittest.TestCase):
    def test_dry_run_command_preserves_client_safety(self) -> None:
        request = BubbleRequest("  open browser  ", screen_consent=True)
        self.assertEqual(
            request.command("freefall"),
            ["freefall", "--text", "open browser", "--mode", "dry-run", "--yes"],
        )

    def test_background_requires_target(self) -> None:
        with self.assertRaises(RequestError):
            BubbleRequest("type hello", mode="background", screen_consent=True).command("freefall")

    def test_background_forwards_target(self) -> None:
        request = BubbleRequest("type hello", mode="background", private="Text Editor", screen_consent=True)
        command = request.command("freefall")
        self.assertEqual(
            command,
            ["freefall", "--text", "type hello", "--mode", "background", "--private", "Text Editor", "--yes"],
        )

    def test_drive_is_refused(self) -> None:
        with self.assertRaises(RequestError):
            BubbleRequest("hello", mode="drive", screen_consent=True).command("freefall")

    def test_consent_is_required(self) -> None:
        with self.assertRaises(RequestError):
            BubbleRequest("hello").command("freefall")

    def test_fake_is_forwarded(self) -> None:
        request = BubbleRequest("hello", screen_consent=True, fake=True)
        self.assertIn("--fake", request.command("freefall"))

    def test_dedicated_brain_and_screenshot_width(self) -> None:
        request = BubbleRequest(
            "hello",
            screen_consent=True,
            brain_url="ws://127.0.0.1:8766/v1/session",
            max_width=1280,
        )
        self.assertEqual(
            request.command("waymoon"),
            [
                "waymoon",
                "--brain",
                "ws://127.0.0.1:8766/v1/session",
                "--text",
                "hello",
                "--mode",
                "dry-run",
                "--max-width",
                "1280",
                "--yes",
            ],
        )

    def test_consent_error_is_provider_neutral(self) -> None:
        with self.assertRaisesRegex(RequestError, "Settings"):
            BubbleRequest("hello").command("waymoon")


if __name__ == "__main__":
    unittest.main()
