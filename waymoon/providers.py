"""Provider metadata and live model catalogs for Waymoon.

This module is deliberately standalone: it uses only the Python standard
library and does not import the backend or any UI code.  API keys are used for
one request only; they are never included in catalog data, cache files, or
log messages.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qsl, urljoin, urlsplit

CACHE_TTL_S = 24 * 60 * 60
TTL_S = CACHE_TTL_S  # Short alias useful to callers that used the old catalog.
MAX_RESPONSE_BYTES = 16 * 1024 * 1024
MAX_BYTES = MAX_RESPONSE_BYTES
ANTHROPIC_VERSION = "2023-06-01"
USER_AGENT = "waymoon-provider-catalog/1"
_MAX_REDIRECTS = 5


class CatalogError(RuntimeError):
    """A catalog could not be fetched, parsed, or read from its cache."""


@dataclass(frozen=True)
class Provider:
    """Static description of one way to reach a model backend."""

    id: str
    name: str
    vendor: str
    default_model: str
    base_url: str
    key_env: str
    models_url: str
    auth: str
    effort_field: str
    default_effort: str
    efforts: tuple[str, ...]
    fetch_with_key: bool
    description: str

    def model_spec(self, model: str) -> str:
        """Return the backend specification for *model*.

        An empty model selects the provider's default, just as the Waymoon
        settings UI does.  The vendor, rather than the catalog ID, is the
        prefix understood by the backend (notably for Mistral and Custom).
        """

        selected = (model or "").strip() or self.default_model
        return f"{self.vendor or self.id}:{selected}"

    def endpoint(self, base_url: str = "") -> str:
        """Return the model-list endpoint for an optional base-URL override.

        ``models_url`` may be an absolute URL or a template containing
        ``{base}``.  An explicit override always denotes the server base and
        therefore selects ``<base>/models`` unless a template says otherwise.
        This keeps Mistral's distinct default models URL while allowing a
        compatible gateway to be used for both planning and discovery.
        """

        if self.id == "fake":
            return ""
        override = (base_url or "").strip()
        base = (override or self.base_url or "").strip().rstrip("/")
        template = (self.models_url or "").strip()
        if "{base}" in template:
            if not base:
                raise ValueError(f"{self.name} requires a base URL")
            return template.replace("{base}", base)
        default_base = (self.base_url or "").strip().rstrip("/")
        is_default_base = not override or base == default_base
        if override and not is_default_base:
            if not base:
                raise ValueError(f"{self.name} requires a base URL")
            return f"{base}/models"
        if template:
            return template
        if not base:
            raise ValueError(f"{self.name} requires a base URL")
        return f"{base}/models"


@dataclass(frozen=True)
class Model:
    """The capabilities advertised by a provider for one model.

    ``None`` means that the provider did not advertise the capability.  It is
    intentionally different from ``False``: an unknown capability must not be
    presented as a confirmed lack of support.
    """

    id: str
    name: str
    vision: bool | None
    tools: bool | None
    audio: bool | None
    context: int = 0
    reasoning: bool | None = None


@dataclass
class Catalog:
    """A model list together with its fetch time and origin."""

    provider: str
    models: list[Model]
    fetched_at: float
    source: str

    @property
    def date(self) -> str:
        """The fetch time in UTC, suitable for display in the UI."""

        return datetime.fromtimestamp(self.fetched_at, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


# Effort fields are metadata for the settings UI.  An empty effort_field means
# that the provider/backend manages reasoning itself; a non-empty field names
# the backend configuration key that can be set directly.  Codex-compatible
# backends use the same metadata convention with "codex_effort".
_LOCAL_EFFORTS = ("", "none", "low", "medium", "high")
_PROVIDER_EFFORTS = ("",)
_MISTRAL_EFFORTS = ("", "low", "medium", "high")

PROVIDERS: tuple[Provider, ...] = (
    Provider(
        id="mistral",
        name="Mistral",
        vendor="openai-compatible",
        default_model="mistral-5-nano",
        base_url="https://api.mistral.ai/openai/v1",
        key_env="MISTRAL_API_KEY",
        models_url="https://api.mistral.ai/v1/models",
        auth="bearer",
        effort_field="reasoning_effort",
        default_effort="",
        efforts=_MISTRAL_EFFORTS,
        fetch_with_key=True,
        description="Mistral models through the OpenAI-compatible planner API.",
    ),
    Provider(
        id="openai",
        name="OpenAI",
        vendor="openai",
        default_model="gpt-6-luna",
        base_url="https://api.openai.com/v1",
        key_env="OPENAI_API_KEY",
        models_url="https://api.openai.com/v1/models",
        auth="bearer",
        effort_field="",
        default_effort="",
        efforts=_PROVIDER_EFFORTS,
        fetch_with_key=True,
        description="OpenAI models with bearer-authenticated model discovery.",
    ),
    Provider(
        id="anthropic",
        name="Anthropic",
        vendor="anthropic",
        default_model="claude-haiku-5-5",
        base_url="https://api.anthropic.com/v1",
        key_env="ANTHROPIC_API_KEY",
        models_url="https://api.anthropic.com/v1/models",
        auth="x-api-key",
        effort_field="",
        default_effort="",
        efforts=_PROVIDER_EFFORTS,
        fetch_with_key=True,
        description="Anthropic models; reasoning effort is managed by the provider.",
    ),
    Provider(
        id="gemini",
        name="Gemini",
        vendor="gemini",
        default_model="gemini-3.1-flash-lite",
        base_url="https://generativelanguage.googleapis.com/v1beta",
        key_env="GEMINI_API_KEY",
        models_url="https://generativelanguage.googleapis.com/v1beta/models",
        auth="x-goog-api-key",
        effort_field="",
        default_effort="",
        efforts=_PROVIDER_EFFORTS,
        fetch_with_key=True,
        description="Google Gemini models with provider-managed thinking settings.",
    ),
    Provider(
        id="openrouter",
        name="OpenRouter",
        vendor="openrouter",
        default_model="anthropic/claude-haiku-5.5",
        base_url="https://openrouter.ai/api/v1",
        key_env="OPENROUTER_API_KEY",
        models_url="https://openrouter.ai/api/v1/models",
        auth="bearer",
        effort_field="",
        default_effort="",
        efforts=_PROVIDER_EFFORTS,
        fetch_with_key=False,
        description="OpenRouter's public model catalog; no key is needed or sent.",
    ),
    Provider(
        id="deepseek",
        name="DeepSeek",
        vendor="deepseek",
        default_model="deepseek-flash",
        base_url="https://api.deepseek.com",
        key_env="DEEPSEEK_API_KEY",
        models_url="https://api.deepseek.com/models",
        auth="bearer",
        effort_field="",
        default_effort="",
        efforts=_PROVIDER_EFFORTS,
        fetch_with_key=True,
        description="DeepSeek models with provider-managed thinking controls.",
    ),
    Provider(
        id="vercel",
        name="Vercel AI Gateway",
        vendor="vercel",
        default_model="openai/gpt-6-luna",
        base_url="https://ai-gateway.vercel.sh/v1",
        key_env="AI_GATEWAY_API_KEY",
        models_url="https://ai-gateway.vercel.sh/v1/models",
        auth="bearer",
        effort_field="",
        default_effort="",
        efforts=_PROVIDER_EFFORTS,
        fetch_with_key=False,
        description="Vercel AI Gateway's public catalog; no key is needed or sent.",
    ),
    Provider(
        id="ollama",
        name="Ollama",
        vendor="ollama",
        default_model="qwen3-vl:4b-instruct",
        base_url="http://localhost:11434/v1",
        key_env="",
        models_url="http://localhost:11434/v1/models",
        auth="none",
        effort_field="reasoning_effort",
        default_effort="none",
        efforts=_LOCAL_EFFORTS,
        fetch_with_key=False,
        description="Models served by a local Ollama instance without authentication.",
    ),
    Provider(
        id="lmstudio",
        name="LM Studio",
        vendor="lmstudio",
        default_model="qwen3-vl:4b-instruct",
        base_url="http://localhost:1234/v1",
        key_env="",
        models_url="http://localhost:1234/v1/models",
        auth="none",
        effort_field="reasoning_effort",
        default_effort="",
        efforts=_LOCAL_EFFORTS,
        fetch_with_key=False,
        description="Models served by LM Studio's OpenAI-compatible local API.",
    ),
    Provider(
        id="vllm",
        name="vLLM",
        vendor="vllm",
        default_model="qwen3-vl:4b-instruct",
        base_url="http://localhost:8000/v1",
        key_env="",
        models_url="http://localhost:8000/v1/models",
        auth="none",
        effort_field="reasoning_effort",
        default_effort="",
        efforts=_LOCAL_EFFORTS,
        fetch_with_key=False,
        description="Models served by a vLLM OpenAI-compatible endpoint.",
    ),
    Provider(
        id="custom",
        name="Custom",
        vendor="openai-compatible",
        default_model="",
        base_url="",
        key_env="OPENAI_COMPATIBLE_API_KEY",
        models_url="{base}/models",
        auth="bearer",
        effort_field="reasoning_effort",
        default_effort="",
        efforts=_LOCAL_EFFORTS,
        fetch_with_key=True,
        description="Any OpenAI-compatible server; discovery uses {base}/models.",
    ),
    Provider(
        id="fake",
        name="Demo",
        vendor="fake",
        default_model="demo",
        base_url="",
        key_env="",
        models_url="",
        auth="none",
        effort_field="",
        default_effort="",
        efforts=("",),
        fetch_with_key=False,
        description="Offline scripted demo (fake:demo); it never uses the network.",
    ),
)

_BY_ID = {item.id: item for item in PROVIDERS}
# Custom gateways commonly allow keyless discovery.  Hosted keyed catalogs
# fail early with a useful message instead of sending an unauthenticated request.
_KEY_REQUIRED = frozenset({"mistral", "openai", "anthropic", "gemini", "deepseek"})


def provider(provider_id: str) -> Provider:
    """Look up a provider by its stable catalog ID."""

    key = (provider_id or "").strip().lower()
    try:
        return _BY_ID[key]
    except KeyError:
        raise ValueError(f"unknown provider {provider_id!r}") from None


# ------------------------------------------------------------------ parsing
_CAPABILITY_KEYS = {
    "vision": (
        "vision",
        "supports_vision",
        "vision_supported",
        "image",
        "images",
        "image_input",
        "image-input",
        "supports_image",
        "supports_images",
        "supportsVision",
        "supportsImage",
        "imageInput",
        "multimodal",
    ),
    "tools": (
        "tools",
        "supports_tools",
        "tools_supported",
        "tool",
        "tool_use",
        "tool-use",
        "function_calling",
        "function-calling",
        "supports_function_calling",
        "supportsTools",
        "toolUse",
        "functionCalling",
        "supportsFunctionCalling",
        "tool_choice",
    ),
    "audio": (
        "audio",
        "supports_audio",
        "audio_supported",
        "audio_input",
        "audio-input",
        "audio_output",
        "audio-output",
        "supports_audio_input",
        "supports_audio_output",
        "supportsAudio",
        "audioInput",
        "supportsAudioInput",
        "speech",
        "voice",
    ),
    "reasoning": (
        "reasoning",
        "supports_reasoning",
        "reasoning_supported",
        "thinking",
        "supports_thinking",
        "thinking_supported",
        "supportsReasoning",
        "supportsThinking",
        "reasoningEffort",
        "reasoning_tokens",
        "reasoningTokens",
        "thinkingConfig",
        "reasoning_effort",
        "reasoning-effort",
        "thinking_config",
        "thinking-config",
        "thinkingLevel",
        "thinkingBudget",
        "supported_thinking_levels",
        "supportedThinkingLevels",
    ),
}
_CAPABILITY_ALIASES = {
    "vision": frozenset({"vision", "image", "images", "image_input", "image-input", "multimodal"}),
    "tools": frozenset(
        {"tools", "tool", "tool_use", "tool-use", "function_calling", "function-calling", "tool_choice"}
    ),
    "audio": frozenset({"audio", "audio_input", "audio-input", "speech", "voice", "audio_output"}),
    "reasoning": frozenset(
        {
            "reasoning",
            "thinking",
            "reasoner",
            "reasoning_effort",
            "reasoning-effort",
            "reasoning_tokens",
            "reasoningTokens",
            "thinking_config",
            "thinking-config",
            "include_reasoning",
        }
    ),
}
_NESTED_CAPABILITY_CONTAINERS = ("capabilities", "capability", "features", "supported_features", "metadata")


def _boolean(value: Any) -> bool | None:
    """Read an explicit boolean without truthiness-coercing arbitrary data."""

    if type(value) is bool:
        return value
    if type(value) is int and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"true", "yes", "1", "enabled", "supported"}:
            return True
        if normalized in {"false", "no", "0", "disabled", "unsupported"}:
            return False
    return None


def _object_boolean(value: Any) -> bool | None:
    """Read a capability from a boolean or a small capability object."""

    direct = _boolean(value)
    if direct is not None:
        return direct
    if isinstance(value, dict):
        for key in ("enabled", "supported", "value"):
            if key in value:
                parsed = _boolean(value[key])
                if parsed is not None:
                    return parsed
        # An object such as {"thinkingConfig": {...}} is positive metadata;
        # an empty object alone is not enough to claim support.
        return True if value else None
    if isinstance(value, list):
        return True if value else False
    return None


def _direct_capability(entry: dict[str, Any], capability: str) -> bool | None:
    containers = [entry]
    for key in _NESTED_CAPABILITY_CONTAINERS:
        value = entry.get(key)
        if isinstance(value, dict):
            containers.append(value)
    for container in containers:
        for key in _CAPABILITY_KEYS[capability]:
            if key not in container:
                continue
            parsed = _object_boolean(container[key])
            if parsed is not None:
                return parsed
            if (
                capability == "reasoning"
                and key
                in {
                    "reasoning_effort",
                    "reasoning-effort",
                    "reasoningEffort",
                    "reasoning_tokens",
                    "reasoningTokens",
                    "thinking_config",
                    "thinking-config",
                    "thinkingConfig",
                    "thinkingLevel",
                    "thinkingBudget",
                    "supported_thinking_levels",
                    "supportedThinkingLevels",
                }
                and container[key] not in (None, "", [], {})
            ):
                # An advertised effort level or thinking configuration is
                # positive evidence even when it is not a boolean.
                return True
    return None


def _normalized_items(value: Any) -> list[str] | None:
    if not isinstance(value, list):
        return None
    return [item.strip().lower().replace("-", "_") for item in value if isinstance(item, str)]


def _collection_capability(entry: dict[str, Any], capability: str) -> bool | None:
    """Read capability lists, preserving unknown rather than inventing False."""

    aliases = _CAPABILITY_ALIASES[capability]
    # Capability lists are positive hints unless they are explicitly empty;
    # supported_parameters below is the authoritative parameter list.
    for key in ("capabilities", "features", "supported_features"):
        items = _normalized_items(entry.get(key))
        if items is None:
            continue
        normalized_aliases = {alias.strip().lower().replace("-", "_") for alias in aliases}
        if any(item in normalized_aliases for item in items):
            return True
        # A non-empty feature list is positive evidence for the features it
        # names, but is not necessarily an exhaustive negative for all others.
        return False if not items else None
    parameters = _normalized_items(entry.get("supported_parameters"))
    if parameters is not None:
        normalized_aliases = {alias.strip().lower().replace("-", "_") for alias in aliases}
        if any(item in normalized_aliases for item in parameters):
            return True
        if capability in {"tools", "reasoning"}:
            return False
    # Tags are useful positive hints but are not necessarily exhaustive.
    for key in ("tags", "labels"):
        items = _normalized_items(entry.get(key))
        if items is None:
            continue
        normalized_aliases = {alias.strip().lower().replace("-", "_") for alias in aliases}
        if any(item in normalized_aliases for item in items):
            return True
    return None


def _modality_lists(entry: dict[str, Any]) -> tuple[list[str] | None, list[str] | None]:
    architecture = entry.get("architecture")
    architecture = architecture if isinstance(architecture, dict) else {}
    modalities = entry.get("modalities")
    modalities = modalities if isinstance(modalities, dict) else {}
    inputs = None
    outputs = None
    for value in (
        architecture.get("input_modalities"),
        entry.get("input_modalities"),
        modalities.get("input"),
        entry.get("inputs"),
    ):
        inputs = _normalized_items(value)
        if inputs is not None:
            break
    for value in (
        architecture.get("output_modalities"),
        entry.get("output_modalities"),
        modalities.get("output"),
        entry.get("outputs"),
    ):
        outputs = _normalized_items(value)
        if outputs is not None:
            break
    return inputs, outputs


def _modality_capability(capability: str, inputs: list[str] | None, outputs: list[str] | None) -> bool | None:
    if capability == "vision":
        if inputs is None:
            return None
        return any(item in {"image", "images", "vision", "image_input"} for item in inputs)
    if capability != "audio":
        return None
    audio_items = {"audio", "speech", "voice", "audio_input", "audio_output"}
    if inputs is not None and any(item in audio_items for item in inputs):
        return True
    if outputs is not None and any(item in audio_items for item in outputs):
        return True
    # Two modality lists describe both directions, so no audio in either is
    # an explicit negative.  With only one direction, audio in the other
    # direction remains unknown and must stay None.
    if inputs is not None and outputs is not None:
        return False
    return None


def _capability(entry: dict[str, Any], capability: str) -> bool | None:
    direct = _direct_capability(entry, capability)
    if direct is not None:
        return direct
    inputs, outputs = _modality_lists(entry)
    modal = _modality_capability(capability, inputs, outputs)
    if modal is not None:
        return modal
    return _collection_capability(entry, capability)


def _context_value(value: Any) -> int:
    if type(value) is bool or value is None:
        return 0
    if isinstance(value, (int, float)):
        if not math.isfinite(float(value)) or value < 0:
            return 0
        return int(value)
    if isinstance(value, str):
        try:
            number = float(value.strip())
        except (TypeError, ValueError):
            return 0
        if not math.isfinite(number) or number < 0:
            return 0
        return int(number)
    return 0


def _context(entry: dict[str, Any]) -> int:
    keys = (
        "context",
        "context_length",
        "contextLength",
        "context_window",
        "contextWindow",
        "max_context_length",
        "maxContextLength",
        "max_context_tokens",
        "maxContextTokens",
        "max_context",
        "maxContext",
        "context_tokens",
        "contextTokens",
        "input_token_limit",
        "inputTokenLimit",
        "max_input_tokens",
        "maxInputTokens",
        "max_position_embeddings",
        "n_ctx",
        "token_limit",
    )
    containers = [entry]
    for key in ("limits", "metadata", "capabilities"):
        value = entry.get(key)
        if isinstance(value, dict):
            containers.append(value)
    for container in containers:
        for key in keys:
            if key not in container:
                continue
            value = container[key]
            if isinstance(value, dict):
                nested = _context(value)
                if nested:
                    return nested
                continue
            parsed = _context_value(value)
            if parsed:
                return parsed
            # An explicitly supplied zero is a valid value, but keep looking
            # for a more specific nonzero limit in another common field.
            if value == 0 or value == "0":
                return 0
    return 0


def _identity(entry: dict[str, Any], *, gemini: bool) -> tuple[str, str] | None:
    raw_id = entry.get("id")
    if raw_id is None and gemini:
        # Gemini names the resource "models/<id>" and uses displayName for
        # the human-readable label.
        raw_id = entry.get("name")
    if raw_id is None:
        raw_id = entry.get("model")
    if isinstance(raw_id, bool) or not isinstance(raw_id, (str, int)):
        return None
    model_id = str(raw_id).strip()
    if gemini and model_id.startswith("models/"):
        model_id = model_id[len("models/") :]
    if not model_id:
        return None
    if gemini:
        raw_name = entry.get("displayName") or entry.get("display_name") or entry.get("name")
    else:
        raw_name = entry.get("name") or entry.get("displayName") or entry.get("display_name")
    if isinstance(raw_name, bool) or not isinstance(raw_name, (str, int)):
        raw_name = model_id
    name = str(raw_name).strip() or model_id
    if gemini and name.startswith("models/"):
        name = name[len("models/") :]
    return model_id, name


def _parse_model(entry: dict[str, Any], *, gemini: bool = False) -> Model | None:
    identity = _identity(entry, gemini=gemini)
    if identity is None:
        return None
    model_id, name = identity
    return Model(
        id=model_id,
        name=name,
        vision=_capability(entry, "vision"),
        tools=_capability(entry, "tools"),
        audio=_capability(entry, "audio"),
        context=_context(entry),
        reasoning=_capability(entry, "reasoning"),
    )


def parse_models(provider_id: str, payload: Any) -> list[Model]:
    """Parse an OpenAI-style, OpenRouter, Vercel, or Gemini model list.

    Invalid rows are ignored so one malformed entry does not hide all other
    models.  A missing or non-list top-level model collection is an error.
    """

    spec = provider(provider_id)
    if not isinstance(payload, dict):
        raise CatalogError(f"{spec.name} catalog response must be a JSON object")
    if "data" in payload:
        rows = payload["data"]
    elif "models" in payload:
        rows = payload["models"]
    else:
        raise CatalogError(f"{spec.name} catalog response has no model list")
    if not isinstance(rows, list):
        raise CatalogError(f"{spec.name} catalog model list must be an array")
    models: list[Model] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        model = _parse_model(row, gemini=spec.id == "gemini")
        if model is not None:
            models.append(model)
    return models


# -------------------------------------------------------------------- cache
def _base_hash(effective_base: str) -> str:
    return hashlib.sha256(effective_base.encode("utf-8")).hexdigest()


def _cache_file(cache_dir: Path, spec: Provider, effective_base: str) -> tuple[Path, str]:
    digest = _base_hash(effective_base)
    # Only the digest is persisted; a URL can itself contain sensitive user
    # information and must not become a cache filename or payload field.
    return Path(cache_dir) / f"{spec.id}-{digest}.json", digest


def _valid_optional_bool(value: Any) -> bool:
    return value is None or type(value) is bool


def _cached_model(row: Any) -> Model | None:
    if not isinstance(row, dict):
        return None
    if not isinstance(row.get("id"), str) or not row["id"].strip():
        return None
    if not isinstance(row.get("name"), str):
        return None
    if any(not _valid_optional_bool(row.get(key)) for key in ("vision", "tools", "audio", "reasoning")):
        return None
    context = row.get("context", 0)
    if type(context) is not int or context < 0:
        return None
    return Model(
        id=row["id"],
        name=row["name"],
        vision=row.get("vision"),
        tools=row.get("tools"),
        audio=row.get("audio"),
        context=context,
        reasoning=row.get("reasoning"),
    )


def _read_cache(path: Path, spec: Provider, digest: str) -> tuple[float, list[Model]] | None:
    try:
        if path.stat().st_size > MAX_RESPONSE_BYTES:
            return None
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            return None
        if payload.get("provider", spec.id) != spec.id:
            return None
        if payload.get("base_url_hash", digest) != digest:
            return None
        fetched_at = payload["fetched_at"]
        if isinstance(fetched_at, bool) or not isinstance(fetched_at, (int, float)):
            return None
        fetched_at = float(fetched_at)
        if not math.isfinite(fetched_at) or fetched_at < 0:
            return None
        rows = payload["models"]
        if not isinstance(rows, list):
            return None
        models = [_cached_model(row) for row in rows]
        if any(model is None for model in models):
            return None
        return fetched_at, [model for model in models if model is not None]
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
        return None


def _secret_in_text(text: str, secret: str) -> bool:
    if not secret:
        return False
    if len(secret) >= 8 and secret in text:
        return True
    # Short keys must not match ordinary words (for example, "o" in
    # "openrouter").  Match a complete credential token instead; longer keys
    # also get the substring check above for echoed key fragments.
    return re.search(rf"(?<![A-Za-z0-9]){re.escape(secret)}(?![A-Za-z0-9])", text) is not None


def _contains_secret(value: Any, secrets: tuple[str, ...]) -> bool:
    if isinstance(value, str):
        return any(_secret_in_text(value, secret) for secret in secrets)
    if isinstance(value, dict):
        return any(_contains_secret(key, secrets) or _contains_secret(item, secrets) for key, item in value.items())
    if isinstance(value, (list, tuple)):
        return any(_contains_secret(item, secrets) for item in value)
    return False


class _UnsafeCacheError(Exception):
    """Internal signal that serializing data would persist a credential."""


def _write_cache(
    path: Path,
    spec: Provider,
    digest: str,
    fetched_at: float,
    models: list[Model],
    secrets: tuple[str, ...],
) -> None:
    rows = [
        {
            "id": model.id,
            "name": model.name,
            "vision": model.vision,
            "tools": model.tools,
            "audio": model.audio,
            "context": model.context,
            "reasoning": model.reasoning,
        }
        for model in models
    ]
    payload = {
        "version": 1,
        "provider": spec.id,
        "base_url_hash": digest,
        "fetched_at": fetched_at,
        "models": rows,
    }
    # Check both the object and its JSON representation before creating a
    # temporary file.  Thus even a malicious echo of a key is never cached.
    if _contains_secret(payload, secrets):
        raise _UnsafeCacheError
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    if _contains_secret(encoded, secrets):
        raise _UnsafeCacheError
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_name = ""
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as temporary:
            temporary_name = temporary.name
            temporary.write(encoded)
            temporary.flush()
            os.fsync(temporary.fileno())
        os.replace(temporary_name, path)
        temporary_name = ""
    finally:
        if temporary_name:
            try:
                Path(temporary_name).unlink(missing_ok=True)
            except OSError:
                pass


# -------------------------------------------------------------------- http
_SENSITIVE_HEADERS = frozenset(
    {"authorization", "proxy-authorization", "cookie", "set-cookie", "x-api-key", "x-goog-api-key"}
)


def _base_headers() -> dict[str, str]:
    return {"Accept": "application/json", "User-Agent": USER_AGENT}


def _auth_headers(auth: str, api_key: str) -> dict[str, str]:
    if not api_key:
        return {}
    if auth == "bearer":
        return {"Authorization": f"Bearer {api_key}"}
    if auth == "x-api-key":
        return {"x-api-key": api_key, "anthropic-version": ANTHROPIC_VERSION}
    if auth == "x-goog-api-key":
        return {"x-goog-api-key": api_key}
    if auth == "none":
        return {}
    raise CatalogError(f"unsupported catalog authentication method {auth!r}")


def _has_sensitive_headers(headers: dict[str, str]) -> bool:
    return any(name.lower() in _SENSITIVE_HEADERS and bool(value) for name, value in headers.items())


def _validate_url(url: str, secrets: tuple[str, ...] = ()) -> None:
    """Allow only HTTP(S) URLs without userinfo or credential query values."""

    if not isinstance(url, str) or any(character in url for character in "\r\n"):
        raise CatalogError("catalog URL is invalid")
    try:
        parts = urlsplit(url)
        # Accessing port also validates malformed numeric ports.
        _ = parts.port
    except ValueError:
        raise CatalogError("catalog URL is invalid") from None
    if parts.scheme.lower() not in {"http", "https"} or not parts.hostname:
        raise CatalogError("catalog URL must use http or https and include a host")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise CatalogError("catalog URL must not contain credentials")
    query_values = [value for _, value in parse_qsl(parts.query, keep_blank_values=True)]
    if parts.fragment:
        query_values.append(parts.fragment)
    if any(secret and secret in query_values for secret in secrets):
        raise CatalogError("catalog URL must not contain credentials")


def _response_status(response: Any) -> int:
    value = getattr(response, "status", None)
    if value is None:
        value = getattr(response, "status_code", None)
    if value is None:
        value = getattr(response, "code", None)
    if value is None:
        getcode = getattr(response, "getcode", None)
        value = getcode() if callable(getcode) else None
    if value is None:
        return 200
    try:
        return int(value)
    except (TypeError, ValueError):
        raise CatalogError("catalog response has an invalid HTTP status") from None


def _response_header(response: Any, name: str) -> str:
    headers = getattr(response, "headers", None)
    getter = getattr(headers, "get", None) if headers is not None else None
    if not callable(getter):
        getter = getattr(response, "getheader", None)
    if not callable(getter):
        return ""
    value = getter(name) or getter(name.lower()) or getter(name.title())
    if isinstance(value, bytes):
        return value.decode("latin-1")
    return str(value) if value is not None else ""


def _read_limited(response: Any) -> bytes:
    """Read at most 16 MiB plus one byte, then reject an oversized body."""

    length = _response_header(response, "Content-Length")
    if length:
        try:
            if int(length) > MAX_RESPONSE_BYTES:
                raise CatalogError("catalog response exceeds the 16 MiB limit")
        except ValueError:
            pass
    try:
        body = response.read(MAX_RESPONSE_BYTES + 1)
    except TypeError:
        # Small test doubles sometimes expose read() without a size argument.
        # The length check below still prevents an oversized body being accepted.
        body = response.read()
    if isinstance(body, str):
        body = body.encode("utf-8")
    if not isinstance(body, bytes):
        raise CatalogError("catalog response body is not bytes")
    if len(body) > MAX_RESPONSE_BYTES:
        raise CatalogError("catalog response exceeds the 16 MiB limit")
    return body


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Make urllib expose redirects to our credential-aware redirect loop."""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        return None


_DEFAULT_OPENER = urllib.request.build_opener(_NoRedirect)


def _default_opener(request: urllib.request.Request, timeout: float) -> Any:
    return _DEFAULT_OPENER.open(request, timeout=timeout)


def _network_reason(exc: Exception) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        return f"HTTP {exc.code}"
    if isinstance(exc, TimeoutError):
        return "timeout"
    if isinstance(exc, urllib.error.URLError):
        return "network error"
    if isinstance(exc, OSError):
        return type(exc).__name__
    return type(exc).__name__


def _response_data(response: Any) -> tuple[int, str, bytes]:
    status = _response_status(response)
    if 300 <= status < 400:
        return status, _response_header(response, "Location"), b""
    if status >= 400:
        return status, "", b""
    return status, "", _read_limited(response)


def _fetch_payload(
    spec: Provider,
    url: str,
    api_key: str,
    timeout: float,
    opener: Callable[[urllib.request.Request, float], Any] | None,
    secrets: tuple[str, ...],
) -> Any:
    """Fetch and decode JSON without ever forwarding credentials on redirect."""

    _validate_url(url, secrets)
    headers = _base_headers()
    if spec.fetch_with_key and spec.auth != "none" and api_key:
        headers.update(_auth_headers(spec.auth, api_key))
    credentialed = _has_sensitive_headers(headers)
    open_request = opener or _default_opener
    current_url = url
    for redirect_count in range(_MAX_REDIRECTS + 1):
        request = urllib.request.Request(current_url, headers=headers, method="GET")
        error_response = False
        try:
            response = open_request(request, timeout)
        except urllib.error.HTTPError as exc:
            if not 300 <= exc.code < 400:
                raise CatalogError(f"HTTP {exc.code}") from None
            response = exc
            error_response = True
        except CatalogError:
            raise
        except Exception as exc:
            raise CatalogError(_network_reason(exc)) from None
        try:
            if error_response:
                status, location, body = _response_data(response)
            else:
                with response as opened:
                    status, location, body = _response_data(response if opened is None else opened)
        except CatalogError:
            raise
        except Exception as exc:
            raise CatalogError(_network_reason(exc)) from None
        finally:
            if error_response:
                response.close()
        if 300 <= status < 400:
            if credentialed:
                raise CatalogError("refusing to send credentials through a redirect")
            if not location:
                raise CatalogError("catalog redirect has no Location header")
            next_url = urljoin(current_url, location)
            _validate_url(next_url, secrets)
            if redirect_count >= _MAX_REDIRECTS:
                raise CatalogError("too many catalog redirects")
            # Public catalogs may redirect, but no authentication or cookie
            # header is carried to the next request, including same-origin ones.
            headers = _base_headers()
            current_url = next_url
            continue
        if status >= 400:
            raise CatalogError(f"HTTP {status}")
        try:
            text = body.decode("utf-8-sig")
            return json.loads(text)
        except (UnicodeDecodeError, ValueError):
            raise CatalogError("catalog response is not valid JSON") from None
    raise CatalogError("too many catalog redirects")


# --------------------------------------------------------------- public load
def _resolve_key(spec: Provider, api_key: str | None) -> str:
    value = api_key
    if value is None and spec.fetch_with_key and spec.key_env:
        value = os.environ.get(spec.key_env)
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise CatalogError("API key must be text")
    if any(character in value for character in "\r\n"):
        raise CatalogError("API key contains invalid characters")
    if spec.id in _KEY_REQUIRED and spec.fetch_with_key and spec.auth != "none" and not value:
        raise CatalogError(f"{spec.key_env} is required to fetch the {spec.name} catalog")
    return value


def _safe_reason(exc: Exception, secrets: tuple[str, ...]) -> str:
    if isinstance(exc, CatalogError):
        reason = str(exc)
    else:
        reason = _network_reason(exc)
    for secret in sorted((item for item in secrets if item), key=len, reverse=True):
        reason = reason.replace(secret, "[redacted]")
    return reason


def load_models(
    provider_id: str,
    *,
    base_url: str = "",
    api_key: str | None = None,
    cache_dir: Path,
    refresh: bool = False,
    now: Callable[[], float] = time.time,
    timeout: float = 15.0,
    opener: Callable[[urllib.request.Request, float], Any] | None = None,
) -> Catalog:
    """Load a provider catalog using fresh cache, network, then stale cache.

    The cache is namespaced by provider and a SHA-256 hash of the effective
    base URL.  A fresh cache is used for 24 hours unless ``refresh`` is true.
    Network and parsing failures fall back to any valid stale cache; if no
    cache exists, a sanitized :class:`CatalogError` is raised.
    """

    spec = provider(provider_id)
    timestamp = float(now())
    if spec.id == "fake":
        # Demo is deliberately static and offline: do not even create a cache
        # directory or resolve an API key.
        return Catalog(
            provider=spec.id,
            models=[Model(id="demo", name="Demo", vision=None, tools=None, audio=None, reasoning=None)],
            fetched_at=timestamp,
            source="fake",
        )

    effective_base = (base_url or "").strip() or (spec.base_url or "").strip()
    effective_base = effective_base.rstrip("/")
    if not effective_base:
        # Use the public method's English error for a missing custom base.
        spec.endpoint(base_url)
    path, digest = _cache_file(Path(cache_dir), spec, effective_base)
    cached = _read_cache(path, spec, digest)
    if cached is not None and not refresh:
        fetched_at, models = cached
        age = timestamp - fetched_at
        if 0 <= age < CACHE_TTL_S:
            return Catalog(provider=spec.id, models=models, fetched_at=fetched_at, source="cache")

    # Read the named environment value for redaction even on public catalogs;
    # _resolve_key separately decides whether it may be sent.  Thus an echoed
    # environment key cannot accidentally be persisted in a public cache.
    environment_key = os.environ.get(spec.key_env, "") if spec.key_env else ""
    secrets = tuple(dict.fromkeys(item for item in (api_key, environment_key) if isinstance(item, str) and item))
    try:
        url = spec.endpoint(base_url)
        key = _resolve_key(spec, api_key)
        secrets = tuple(dict.fromkeys(secrets + ((key,) if key else ())))
        payload = _fetch_payload(spec, url, key, timeout, opener, secrets)
        models = parse_models(spec.id, payload)
    except Exception as exc:
        reason = _safe_reason(exc, secrets)
        if cached is not None:
            fetched_at, models = cached
            return Catalog(
                provider=spec.id,
                models=models,
                fetched_at=fetched_at,
                source=f"stale cache (network failed: {reason})",
            )
        raise CatalogError(f"could not fetch the {spec.name} catalog ({reason}); no cached copy") from None

    catalog = Catalog(provider=spec.id, models=models, fetched_at=timestamp, source="network")
    try:
        _write_cache(path, spec, digest, timestamp, models, secrets)
    except (OSError, _UnsafeCacheError):
        # A read-only cache or a response echoing a credential must not turn a
        # successful fetch into a failed catalog load.
        catalog.source = "network (cache write failed)"
    return catalog


__all__ = [
    "ANTHROPIC_VERSION",
    "CACHE_TTL_S",
    "Catalog",
    "CatalogError",
    "MAX_RESPONSE_BYTES",
    "Model",
    "PROVIDERS",
    "Provider",
    "load_models",
    "parse_models",
    "provider",
]
