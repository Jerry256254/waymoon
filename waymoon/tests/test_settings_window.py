from __future__ import annotations

from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from settings import default_settings
from settings_window import Gtk, SettingsWindow


class KeyStorageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.data = default_settings()
        self.entry = Mock()
        self.entry.get_text.return_value = "secret"
        self.status = Mock()

    def window(self) -> SimpleNamespace:
        return SimpleNamespace(_locked=False, store=SimpleNamespace(data=self.data))

    @patch("settings_window.keyring.set_secret")
    def test_unsaved_endpoint_has_explicit_save_settings_warning(self, set_secret: Mock) -> None:
        scope = "https://example.com/v1"

        SettingsWindow._store_key(self.window(), "planner", "mistral", self.entry, self.status, scope=scope)

        set_secret.assert_called_once_with("planner", "mistral", "secret", scope=scope)
        message = self.status.set_subtitle.call_args.args[0]
        self.assertIn(scope, message)
        self.assertIn("Save Settings to use this provider/endpoint", message)

    @patch("settings_window.keyring.set_secret")
    def test_saved_endpoint_has_no_pending_warning(self, set_secret: Mock) -> None:
        scope = self.data["providers"]["mistral"]["base_url"]

        SettingsWindow._store_key(self.window(), "planner", "mistral", self.entry, self.status, scope=scope)

        set_secret.assert_called_once()
        message = self.status.set_subtitle.call_args.args[0]
        self.assertIn(scope, message)
        self.assertNotIn("Save Settings", message)

    @patch("settings_window.keyring.set_secret")
    def test_invalid_endpoint_is_never_sent_to_keyring(self, set_secret: Mock) -> None:
        SettingsWindow._store_key(
            self.window(), "planner", "mistral", self.entry, self.status, scope="http://example.com/v1"
        )

        set_secret.assert_not_called()
        self.assertIn("https", self.status.set_subtitle.call_args.args[0])
        self.entry.set_text.assert_not_called()

    def test_key_collection_errors_are_shown(self) -> None:
        window = self.window()
        window._collect = Mock(side_effect=ValueError("Invalid provider"))

        allowed = SettingsWindow._collect_key_action(window, self.status)

        self.assertFalse(allowed)
        self.assertEqual(self.status.set_subtitle.call_args.args[0], "Invalid provider")

    @patch("settings_window.keyring.clear")
    def test_locked_key_removal_is_refused(self, clear: Mock) -> None:
        window = self.window()
        window._locked = True

        SettingsWindow._clear_key(window, "planner", "mistral", "https://api.mistral.ai/v1", self.status)

        clear.assert_not_called()
        self.assertIn("locked", self.status.set_subtitle.call_args.args[0])

    def test_delayed_confirmation_cannot_run_after_locking(self) -> None:
        window = self.window()
        window._locked = True
        dialog = Mock()
        window._confirm_dialogs = {dialog}
        callback = Mock()

        SettingsWindow._confirm_response(window, dialog, Gtk.ResponseType.OK, callback)

        callback.assert_not_called()
        dialog.destroy.assert_called_once_with()
        self.assertEqual(window._confirm_dialogs, set())


if __name__ == "__main__":
    unittest.main()
