from __future__ import annotations

import os
import unittest
from unittest.mock import patch

import keyring


class KeyringTests(unittest.TestCase):
    @patch("keyring.shutil.which", return_value="/usr/bin/secret-tool")
    @patch("keyring.subprocess.run")
    def test_secret_is_passed_by_stdin_not_argv(self, run, _which) -> None:
        run.return_value.returncode = 0
        keyring.set_secret("planner", "mistral", "secret-value")
        args, kwargs = run.call_args
        self.assertNotIn("secret-value", args[0])
        self.assertEqual(kwargs["input"], "secret-value")
        self.assertTrue(kwargs["capture_output"])

    @patch("keyring.shutil.which", return_value="/usr/bin/secret-tool")
    @patch("keyring.subprocess.run")
    def test_lookup_returns_secret_without_printing_it(self, run, _which) -> None:
        run.return_value.returncode = 0
        run.return_value.stdout = "secret-value\n"
        self.assertEqual(keyring.get("planner", "mistral"), "secret-value")
        self.assertNotIn("secret-value", run.call_args.args[0])

    @patch("keyring.get", return_value="keyring-secret")
    def test_environment_has_precedence(self, _get) -> None:
        with patch.dict(os.environ, {"MISTRAL_API_KEY": "environment-secret"}):
            self.assertEqual(
                keyring.resolve("planner", "mistral", "MISTRAL_API_KEY"),
                ("environment-secret", "environment"),
            )
        self.assertEqual(keyring.resolve("planner", "mistral", "MISSING_KEY"), ("keyring-secret", "keyring"))

    @patch("keyring.shutil.which", return_value="/usr/bin/secret-tool")
    @patch("keyring.subprocess.run")
    def test_keyring_account_is_scoped_to_base_url(self, run, _which) -> None:
        run.return_value.returncode = 0
        keyring.set_secret("planner", "custom", "secret-value", scope="https://one.example/v1")
        keyring.set_secret("planner", "custom", "secret-value", scope="https://two.example/v1")
        accounts = [call.args[0][-1] for call in run.call_args_list]
        self.assertNotEqual(accounts[0], accounts[1])
        self.assertNotIn("secret-value", "".join(accounts))

    def test_multiline_secret_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            keyring.set_secret("planner", "mistral", "two\nlines")


if __name__ == "__main__":
    unittest.main()
