from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import tempfile
import tomllib
import unittest
from unittest.mock import patch

from settings import SettingsStore, backend_toml, ensure_provider, key_scope_is_active, validate, voice_privacy_allowed


class SettingsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        root = Path(self.temporary.name)
        self.store = SettingsStore(root / "config", root / "cache")
        self.store.data["data_dir"] = str(root / "data")
        self.store.data["runs_dir"] = str(root / "runs")

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_default_mistral_backend_config(self) -> None:
        parsed = tomllib.loads(backend_toml(self.store.data))
        self.assertEqual(parsed["provider"], "openai-compatible:mistral-5-nano")
        self.assertEqual(parsed["decider"], "local")
        self.assertEqual(parsed["stt"], "off")
        self.assertEqual(parsed["base_urls"]["openai-compatible"], "https://api.mistral.ai/openai/v1")
        self.assertEqual(parsed["keys"]["openai-compatible"], "MISTRAL_API_KEY")

    def test_custom_provider_url_model_and_effort(self) -> None:
        self.store.data["provider"] = "custom"
        state = ensure_provider(self.store.data, "custom")
        state.update(model="my-model", base_url="https://example.com/v1", key_env="CUSTOM_KEY", effort="low")
        parsed = tomllib.loads(backend_toml(self.store.data))
        self.assertEqual(parsed["provider"], "openai-compatible:my-model")
        self.assertEqual(parsed["reasoning_effort"], "low")
        self.assertEqual(parsed["base_urls"]["openai-compatible"], "https://example.com/v1")
        self.assertEqual(parsed["keys"]["openai-compatible"], "CUSTOM_KEY")

    def test_fake_backend_is_offline(self) -> None:
        parsed = tomllib.loads(backend_toml(self.store.data, fake=True))
        self.assertEqual(parsed["provider"], "fake:demo")
        self.assertEqual(parsed["decider"], "local")
        self.assertEqual(parsed["stt"], "off")
        self.assertNotIn("base_urls", parsed)
        self.assertNotIn("keys", parsed)

    def test_structured_decider_uses_selected_planner(self) -> None:
        self.store.data["decider"] = "structured"
        parsed = tomllib.loads(backend_toml(self.store.data))
        self.assertEqual(parsed["decider"], "structured:openai-compatible:mistral-5-nano")

    def test_secret_is_in_process_environment_but_never_in_files(self) -> None:
        with patch("settings.keyring.resolve", return_value=("super-secret", "keyring")) as resolve:
            self.store.save()
            env = self.store.backend_environment()
        resolve.assert_called_with("planner", "mistral", "MISTRAL_API_KEY", scope="https://api.mistral.ai/openai/v1")
        self.assertEqual(env["MISTRAL_API_KEY"], "super-secret")
        self.assertEqual(env["WAYMOON_BRAIN_PORT"], "8766")
        self.assertEqual(env["WAYMOON_CONFIG"], str(self.store.backend_path))
        self.assertNotIn("super-secret", self.store.path.read_text())
        self.assertNotIn("super-secret", self.store.backend_path.read_text())

    def test_settings_roundtrip_and_permissions(self) -> None:
        self.store.ensure_provider("mistral")["model"] = "different-model"
        self.store.save()
        loaded = SettingsStore(self.store.config_dir, self.store.cache_dir)
        self.assertEqual(loaded.provider_state("mistral")["model"], "different-model")
        self.assertEqual(os.stat(self.store.path).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(self.store.backend_path).st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(self.store.path.read_text())["version"], 1)

    def test_credentials_in_custom_url_are_rejected(self) -> None:
        self.store.data["provider"] = "custom"
        state = ensure_provider(self.store.data, "custom")
        state.update(model="model", base_url="https://user:password@example.com/v1")
        with self.assertRaises(ValueError):
            validate(self.store.data)

    def test_remote_cleartext_planner_and_speech_urls_are_rejected(self) -> None:
        self.store.data["provider"] = "custom"
        state = ensure_provider(self.store.data, "custom")
        state.update(model="model", base_url="http://example.com/v1")
        with self.assertRaisesRegex(ValueError, "https"):
            validate(self.store.data)
        self.store.data["provider"] = "mistral"
        self.store.data["stt"]["base_url"] = "http://example.com/v1"
        with self.assertRaisesRegex(ValueError, "https"):
            validate(self.store.data)

    def test_loopback_cleartext_url_is_allowed(self) -> None:
        self.store.data["provider"] = "custom"
        state = ensure_provider(self.store.data, "custom")
        state.update(model="model", base_url="http://127.0.0.1:9000/v1")
        validate(self.store.data)

    def test_voice_privacy_recheck_detects_recipient_and_consent_changes(self) -> None:
        self.store.data["screen_consent"] = True
        self.store.data["audio_consent"] = True
        original = copy.deepcopy(self.store.data)
        self.assertTrue(voice_privacy_allowed(self.store.data, original))
        mutations = [
            ("planner model", ("providers", "mistral", "model"), "another-model"),
            ("planner endpoint", ("providers", "mistral", "base_url"), "https://example.com/v1"),
            ("planner key", ("providers", "mistral", "key_env"), "ANOTHER_KEY"),
            ("speech model", ("stt", "model"), "another-stt-model"),
            ("speech endpoint", ("stt", "base_url"), "https://example.com/v1"),
            ("speech key", ("stt", "key_env"), "ANOTHER_STT_KEY"),
            ("screen consent", ("screen_consent",), False),
            ("audio consent", ("audio_consent",), False),
        ]
        for label, path, value in mutations:
            with self.subTest(label):
                current = copy.deepcopy(original)
                target = current
                for key in path[:-1]:
                    target = target[key]
                target[path[-1]] = value
                self.assertFalse(voice_privacy_allowed(current, original))

    def test_key_scope_must_match_the_saved_provider_and_endpoint(self) -> None:
        planner_scope = self.store.data["providers"]["mistral"]["base_url"]
        speech_scope = self.store.data["stt"]["base_url"]
        self.assertTrue(key_scope_is_active(self.store.data, "planner", "mistral", planner_scope))
        self.assertTrue(key_scope_is_active(self.store.data, "stt", "mistral", speech_scope))
        self.assertFalse(key_scope_is_active(self.store.data, "planner", "mistral", "https://example.com/v1"))
        self.assertFalse(key_scope_is_active(self.store.data, "planner", "openai", planner_scope))
        self.assertFalse(key_scope_is_active(self.store.data, "stt", "mistral", "https://example.com/v1"))
        self.assertFalse(key_scope_is_active(self.store.data, "stt", "openai", speech_scope))

    def test_semantically_invalid_saved_settings_are_rejected_on_load(self) -> None:
        self.store.config_dir.mkdir(parents=True)
        invalid = copy.deepcopy(self.store.data)
        invalid["mode"] = "drive"
        self.store.path.write_text(json.dumps(invalid), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Unknown Waymoon mode"):
            SettingsStore(self.store.config_dir, self.store.cache_dir)

    def test_invalid_brain_port_is_rejected(self) -> None:
        self.store.data["brain_port"] = 80
        with self.assertRaises(ValueError):
            validate(self.store.data)


if __name__ == "__main__":
    unittest.main()
