from __future__ import annotations

import io
import json
import os
from dataclasses import FrozenInstanceError
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from providers import (
    CACHE_TTL_S,
    MAX_RESPONSE_BYTES,
    Catalog,
    CatalogError,
    Model,
    PROVIDERS,
    load_models,
    parse_models,
    provider,
)


SECRET = "test-secret-that-must-not-be-cached"


class FakeResponse:
    """A small context-managed urllib-like response."""

    def __init__(self, payload=None, *, body: bytes | None = None, status: int = 200, headers=None) -> None:
        self.body = json.dumps(payload).encode("utf-8") if body is None else body
        self.status = status
        self.headers = headers or {}
        self._stream = io.BytesIO(self.body)
        self.closed = False

    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *_args) -> None:
        self.closed = True

    def read(self, size: int = -1) -> bytes:
        return self._stream.read(size)

    def getcode(self) -> int:
        return self.status


class FakeOpener:
    def __init__(self, *results) -> None:
        self.results = list(results)
        self.requests = []
        self.timeouts = []

    def __call__(self, request, timeout):
        self.requests.append(request)
        self.timeouts.append(timeout)
        if not self.results:
            raise AssertionError("unexpected network request")
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


def data(*rows) -> dict:
    return {"data": list(rows)}


def headers(request) -> dict[str, str]:
    return {name.lower(): value for name, value in request.header_items()}


class ProviderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.cache = Path(self.temporary.name) / "cache"
        self.now = 1_700_000_000.0

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def load(self, provider_id: str, opener, **kwargs) -> Catalog:
        return load_models(
            provider_id,
            cache_dir=self.cache,
            now=lambda: self.now,
            opener=opener,
            **kwargs,
        )

    def test_provider_registry_and_frozen_specs(self) -> None:
        self.assertEqual(
            tuple(item.id for item in PROVIDERS),
            (
                "mistral",
                "openai",
                "anthropic",
                "gemini",
                "openrouter",
                "deepseek",
                "vercel",
                "ollama",
                "lmstudio",
                "vllm",
                "custom",
                "fake",
            ),
        )
        for item in PROVIDERS:
            self.assertIs(provider(item.id), item)
            self.assertIn(item.default_effort, item.efforts)
            self.assertIn(item.effort_field, ("", "reasoning_effort", "codex_effort"))
        with self.assertRaises(FrozenInstanceError):
            provider("mistral").name = "Changed"
        with self.assertRaises(ValueError):
            provider("not-a-provider")

    def test_effort_metadata_matches_backend_capabilities(self) -> None:
        self.assertEqual(provider("mistral").efforts, ("", "low", "medium", "high"))
        self.assertEqual(provider("mistral").default_effort, "")
        for provider_id in ("openai", "anthropic", "gemini", "openrouter", "deepseek", "vercel"):
            self.assertEqual(provider(provider_id).effort_field, "")
            self.assertEqual(provider(provider_id).efforts, ("",))
        for provider_id in ("mistral", "ollama", "lmstudio", "vllm", "custom"):
            self.assertEqual(provider(provider_id).effort_field, "reasoning_effort")

    def test_mistral_and_custom_provider_specs(self) -> None:
        mistral = provider("mistral")
        self.assertEqual(mistral.vendor, "openai-compatible")
        self.assertEqual(mistral.base_url, "https://api.mistral.ai/openai/v1")
        self.assertEqual(mistral.models_url, "https://api.mistral.ai/v1/models")
        self.assertEqual(mistral.key_env, "MISTRAL_API_KEY")
        self.assertEqual(mistral.default_model, "mistral-5-nano")
        self.assertEqual(mistral.model_spec(""), "openai-compatible:mistral-5-nano")
        self.assertEqual(mistral.model_spec("  other-model  "), "openai-compatible:other-model")
        self.assertEqual(mistral.endpoint(""), "https://api.mistral.ai/v1/models")
        self.assertEqual(mistral.endpoint(mistral.base_url), "https://api.mistral.ai/v1/models")
        self.assertEqual(mistral.endpoint("https://gateway.example/v1/"), "https://gateway.example/v1/models")

        custom = provider("custom")
        self.assertEqual(custom.vendor, "openai-compatible")
        self.assertEqual(custom.endpoint("https://gateway.example/v1/"), "https://gateway.example/v1/models")
        self.assertEqual(custom.model_spec("my-model"), "openai-compatible:my-model")
        self.assertEqual(provider("fake").model_spec(""), "fake:demo")

    def test_catalog_date_is_utc_and_model_is_frozen(self) -> None:
        catalog = Catalog("openrouter", [], 0.0, "cache")
        self.assertEqual(catalog.date, "1970-01-01 00:00 UTC")
        model = Model("model-id", "Model", None, None, None)
        self.assertEqual(model.context, 0)
        self.assertIsNone(model.reasoning)
        with self.assertRaises(FrozenInstanceError):
            model.id = "changed"

    def test_generic_parsing_preserves_unknown_capabilities(self) -> None:
        models = parse_models(
            "custom",
            data(
                {
                    "id": "known",
                    "name": "Known model",
                    "vision": True,
                    "tools": False,
                    "audio": None,
                    "reasoning": True,
                    "context_length": "12345",
                },
                {"id": "unknown"},
                {"name": "missing id is ignored"},
                "not an object",
            ),
        )
        self.assertEqual([model.id for model in models], ["known", "unknown"])
        known, unknown = models
        self.assertEqual(known.name, "Known model")
        self.assertIs(known.vision, True)
        self.assertIs(known.tools, False)
        self.assertIsNone(known.audio)
        self.assertIs(known.reasoning, True)
        self.assertEqual(known.context, 12345)
        self.assertIsNone(unknown.vision)
        self.assertIsNone(unknown.tools)
        self.assertIsNone(unknown.audio)
        self.assertIsNone(unknown.reasoning)
        self.assertEqual(unknown.context, 0)

    def test_partial_capability_lists_do_not_invent_negative_capabilities(self) -> None:
        model = parse_models("custom", data({"id": "partial", "capabilities": ["vision"]}))[0]
        self.assertIs(model.vision, True)
        self.assertIsNone(model.tools)
        self.assertIsNone(model.audio)
        self.assertIsNone(model.reasoning)

        input_only = parse_models(
            "custom",
            data({"id": "input-only", "input_modalities": ["text"]}),
        )[0]
        self.assertIs(input_only.vision, False)
        self.assertIsNone(input_only.audio)

    def test_openrouter_architecture_and_parameters(self) -> None:
        models = parse_models(
            "openrouter",
            data(
                {
                    "id": "vendor/vision",
                    "architecture": {"input_modalities": ["text", "image"], "output_modalities": ["text"]},
                    "supported_parameters": ["tools", "reasoning"],
                    "context_length": 64000,
                },
                {
                    "id": "vendor/text",
                    "architecture": {"input_modalities": ["text"]},
                    "supported_parameters": [],
                },
            ),
        )
        vision, text = models
        self.assertIs(vision.vision, True)
        self.assertIs(vision.tools, True)
        self.assertIs(vision.reasoning, True)
        self.assertEqual(vision.context, 64000)
        self.assertIs(text.vision, False)
        self.assertIs(text.tools, False)
        self.assertIs(text.reasoning, False)

    def test_gemini_and_vercel_shapes(self) -> None:
        gemini = parse_models(
            "gemini",
            {
                "models": [
                    {
                        "name": "models/gemini-test",
                        "displayName": "Gemini Test",
                        "inputTokenLimit": 8192,
                        "thinking": True,
                    },
                    {"name": "models/gemini-plain"},
                ]
            },
        )
        self.assertEqual([model.id for model in gemini], ["gemini-test", "gemini-plain"])
        self.assertEqual(gemini[0].name, "Gemini Test")
        self.assertEqual(gemini[0].context, 8192)
        self.assertIs(gemini[0].reasoning, True)
        self.assertIsNone(gemini[1].vision)
        self.assertIsNone(gemini[1].tools)

        vercel = parse_models(
            "vercel",
            data(
                {
                    "id": "vendor/model",
                    "context_window": 32000,
                    "tags": ["vision", "tool-use", "reasoning"],
                    "modalities": {"input": ["text", "image"], "output": ["text"]},
                }
            ),
        )
        self.assertIs(vercel[0].vision, True)
        self.assertIs(vercel[0].tools, True)
        self.assertIs(vercel[0].reasoning, True)
        self.assertEqual(vercel[0].context, 32000)

    def test_malformed_payloads_are_rejected(self) -> None:
        for payload in (None, [], {}, {"data": {}}, {"models": None}, {"data": None, "models": {}}):
            with self.subTest(payload=payload):
                with self.assertRaises(CatalogError):
                    parse_models("openrouter", payload)

    def test_bearer_auth_and_cache_never_contain_key(self) -> None:
        opener = FakeOpener(FakeResponse(data({"id": "mistral-model"})))
        catalog = self.load("mistral", opener, api_key=SECRET, timeout=3.0)
        self.assertEqual(catalog.source, "network")
        self.assertEqual(opener.requests[0].full_url, "https://api.mistral.ai/v1/models")
        self.assertEqual(opener.timeouts, [3.0])
        self.assertEqual(headers(opener.requests[0]).get("authorization"), f"Bearer {SECRET}")
        files = list(self.cache.glob("*.json"))
        self.assertEqual(len(files), 1)
        contents = files[0].read_text(encoding="utf-8")
        self.assertNotIn(SECRET, contents)
        self.assertNotIn("authorization", contents.lower())
        self.assertNotIn("api_key", contents)
        self.assertEqual(list(self.cache.glob("*.tmp")), [])

    def test_environment_key_and_other_auth_headers(self) -> None:
        with patch.dict(os.environ, {"OPENAI_API_KEY": SECRET}, clear=False):
            openai_opener = FakeOpener(FakeResponse(data({"id": "openai-model"})))
            self.load("openai", openai_opener)
        self.assertEqual(headers(openai_opener.requests[0]).get("authorization"), f"Bearer {SECRET}")

        anthropic_opener = FakeOpener(FakeResponse(data({"id": "claude-model"})))
        self.load("anthropic", anthropic_opener, api_key=SECRET)
        anthropic_headers = headers(anthropic_opener.requests[0])
        self.assertEqual(anthropic_headers.get("x-api-key"), SECRET)
        self.assertEqual(anthropic_headers.get("anthropic-version"), "2023-06-01")

        gemini_opener = FakeOpener(FakeResponse({"models": []}))
        self.load("gemini", gemini_opener, api_key=SECRET)
        self.assertEqual(headers(gemini_opener.requests[0]).get("x-goog-api-key"), SECRET)

        local_opener = FakeOpener(FakeResponse(data({"id": "local-model"})))
        self.load("ollama", local_opener, api_key=SECRET)
        local_headers = headers(local_opener.requests[0])
        self.assertNotIn("authorization", local_headers)
        self.assertNotIn("x-api-key", local_headers)
        self.assertNotIn("x-goog-api-key", local_headers)

    def test_public_router_catalogs_need_and_send_no_key(self) -> None:
        for provider_id in ("openrouter", "vercel"):
            with self.subTest(provider=provider_id):
                with patch.dict(os.environ, {provider(provider_id).key_env: SECRET}, clear=False):
                    opener = FakeOpener(FakeResponse(data({"id": "public-model"})))
                    catalog = self.load(provider_id, opener, api_key=SECRET)
                self.assertEqual(catalog.source, "network")
                request_headers = headers(opener.requests[0])
                self.assertNotIn("authorization", request_headers)
                self.assertNotIn("x-api-key", request_headers)
                self.assertNotIn("x-goog-api-key", request_headers)
                self.assertNotIn(SECRET, "".join(path.read_text() for path in self.cache.glob("*.json")))

    def test_short_public_key_is_not_treated_as_url_text(self) -> None:
        opener = FakeOpener(FakeResponse(data({"id": "public-model"})))
        catalog = self.load("openrouter", opener, api_key="o")
        self.assertEqual(catalog.source, "network")
        self.assertNotIn("authorization", headers(opener.requests[0]))

    def test_fresh_cache_avoids_network(self) -> None:
        opener = FakeOpener(FakeResponse(data({"id": "cached-model"})))
        first = self.load("openrouter", opener)
        self.now += 3600
        second = self.load("openrouter", FakeOpener())
        self.assertEqual(first.source, "network")
        self.assertEqual(second.source, "cache")
        self.assertEqual(second.fetched_at, first.fetched_at)
        self.assertEqual([model.id for model in second.models], ["cached-model"])
        self.assertEqual(len(opener.requests), 1)

    def test_stale_cache_falls_back_and_refresh_bypasses_fresh_cache(self) -> None:
        first_opener = FakeOpener(FakeResponse(data({"id": "old-model"})))
        first = self.load("openrouter", first_opener)
        self.now += CACHE_TTL_S + 1
        stale = self.load("openrouter", FakeOpener(OSError("offline")))
        self.assertTrue(stale.source.startswith("stale cache"))
        self.assertEqual(stale.fetched_at, first.fetched_at)
        self.assertEqual([model.id for model in stale.models], ["old-model"])

        self.now += 1
        refreshed_opener = FakeOpener(FakeResponse(data({"id": "new-model"})))
        refreshed = self.load("openrouter", refreshed_opener, refresh=True)
        self.assertEqual(refreshed.source, "network")
        self.assertEqual([model.id for model in refreshed.models], ["new-model"])
        self.assertEqual(len(refreshed_opener.requests), 1)

        self.now += 1
        refreshed_stale = self.load("openrouter", FakeOpener(OSError("offline")), refresh=True)
        self.assertTrue(refreshed_stale.source.startswith("stale cache"))
        self.assertEqual(refreshed_stale.fetched_at, refreshed.fetched_at)
        self.assertEqual([model.id for model in refreshed_stale.models], ["new-model"])

    def test_custom_base_urls_have_isolated_cache_entries(self) -> None:
        first_opener = FakeOpener(FakeResponse(data({"id": "one"})))
        second_opener = FakeOpener(FakeResponse(data({"id": "two"})))
        first = self.load("custom", first_opener, base_url="https://one.example/v1")
        second = self.load("custom", second_opener, base_url="https://two.example/v1")
        self.assertEqual([model.id for model in first.models], ["one"])
        self.assertEqual([model.id for model in second.models], ["two"])
        self.assertEqual(first_opener.requests[0].full_url, "https://one.example/v1/models")
        self.assertEqual(second_opener.requests[0].full_url, "https://two.example/v1/models")
        self.assertEqual(len(list(self.cache.glob("custom-*.json"))), 2)

        cached = self.load("custom", FakeOpener(), base_url="https://one.example/v1")
        self.assertEqual(cached.source, "cache")
        self.assertEqual([model.id for model in cached.models], ["one"])

    def test_malformed_network_response_uses_stale_cache_or_raises(self) -> None:
        with self.assertRaises(CatalogError):
            self.load("openrouter", FakeOpener(FakeResponse(body=b"not json")))

        self.load("openrouter", FakeOpener(FakeResponse(data({"id": "stored"}))))
        self.now += CACHE_TTL_S + 1
        stale = self.load("openrouter", FakeOpener(FakeResponse(body=b"not json")))
        self.assertTrue(stale.source.startswith("stale cache"))
        self.assertEqual([model.id for model in stale.models], ["stored"])

    def test_response_cap_and_credentialed_redirect_are_enforced(self) -> None:
        with self.assertRaises(CatalogError):
            self.load(
                "openrouter",
                FakeOpener(FakeResponse(body=b"x" * (MAX_RESPONSE_BYTES + 1))),
            )

        opener = FakeOpener(
            FakeResponse(body=b"", status=302, headers={"Location": "https://evil.example/models"}),
            FakeResponse(data({"id": "should-not-be-fetched"})),
        )
        with self.assertRaises(CatalogError):
            self.load("mistral", opener, api_key=SECRET)
        self.assertEqual(len(opener.requests), 1)

    def test_public_redirect_is_followed_without_credentials(self) -> None:
        opener = FakeOpener(
            FakeResponse(body=b"", status=302, headers={"Location": "https://example.test/v2/models"}),
            FakeResponse(data({"id": "redirected"})),
        )
        catalog = self.load(
            "openrouter",
            opener,
            base_url="https://example.test/api/v1",
            api_key=SECRET,
        )
        self.assertEqual([model.id for model in catalog.models], ["redirected"])
        self.assertEqual(len(opener.requests), 2)
        self.assertEqual(opener.requests[1].full_url, "https://example.test/v2/models")
        for request in opener.requests:
            self.assertNotIn("authorization", headers(request))

    def test_fake_is_offline_and_does_not_create_cache(self) -> None:
        catalog = self.load("fake", FakeOpener())
        self.assertEqual(catalog.provider, "fake")
        self.assertEqual(catalog.source, "fake")
        self.assertEqual([model.id for model in catalog.models], ["demo"])
        self.assertFalse(self.cache.exists())


if __name__ == "__main__":
    unittest.main()
