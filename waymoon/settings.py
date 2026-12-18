"""Validated Waymoon settings and Freefall-compatible backend configuration."""

from __future__ import annotations

import copy
import json
import os
import re
import tempfile
from pathlib import Path

import keyring
from mistral_stt import stt_provider
from providers import provider
from urls import validate_http_url


CONFIG_VERSION = 1
DEFAULT_BRAIN_PORT = 8766
ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _provider_defaults(provider_id: str) -> dict[str, str]:
    item = provider(provider_id)
    return {
        "model": item.default_model,
        "base_url": item.base_url,
        "key_env": item.key_env,
        "effort": item.default_effort,
    }


def _stt_defaults(provider_id: str = "mistral") -> dict[str, str]:
    item = stt_provider(provider_id)
    return {
        "provider": provider_id,
        "model": item.model,
        "base_url": item.base_url,
        "key_env": item.key_env,
        "language": "",
    }


def default_settings() -> dict:
    return {
        "version": CONFIG_VERSION,
        "provider": "mistral",
        "providers": {"mistral": _provider_defaults("mistral")},
        "decider": "local",
        "stt": _stt_defaults(),
        "mode": "dry-run",
        "background_target": "",
        "screen_consent": False,
        "audio_consent": False,
        "auto_fetch": True,
        "capture": {
            "fps": 4.0,
            "jpeg_quality": 70,
            "max_edge": 1280,
            "frames_per_turn": 1,
            "max_tokens": 600,
        },
        "data_dir": str(Path.home() / ".local/share/waymoon"),
        "runs_dir": str(Path.home() / ".local/share/waymoon/runs"),
        "brain_port": DEFAULT_BRAIN_PORT,
    }


def _merged(default: dict, loaded: dict) -> dict:
    result = copy.deepcopy(default)
    for key, value in loaded.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _merged(result[key], value)
        else:
            result[key] = value
    return result


def load_settings(path: Path) -> dict:
    if not path.exists():
        return default_settings()
    if path.stat().st_size > 1024 * 1024:
        raise ValueError("Waymoon settings are larger than 1 MiB")
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"Could not read Waymoon settings: {exc}") from exc
    if not isinstance(loaded, dict) or loaded.get("version") != CONFIG_VERSION:
        raise ValueError("Unsupported Waymoon settings format")
    result = _merged(default_settings(), loaded)
    validate(result)
    return result


def provider_state(data: dict, provider_id: str) -> dict[str, str]:
    return _merged(_provider_defaults(provider_id), data.get("providers", {}).get(provider_id, {}))


def ensure_provider(data: dict, provider_id: str) -> dict[str, str]:
    states = data.setdefault("providers", {})
    if provider_id not in states:
        states[provider_id] = _provider_defaults(provider_id)
    return states[provider_id]


def stt_state(data: dict) -> dict[str, str]:
    current = data.get("stt", {})
    provider_id = current.get("provider", "mistral")
    return _merged(_stt_defaults(provider_id), current)


def planner_spec(data: dict, *, fake: bool = False) -> str:
    if fake:
        return "fake:demo"
    provider_id = data["provider"]
    state = provider_state(data, provider_id)
    return provider(provider_id).model_spec(state["model"].strip())


def voice_privacy_snapshot(data: dict, *, fake: bool = False) -> tuple:
    """Return the planner/speech recipients and consents for a voice request."""
    if fake:
        planner = ("fake", "demo", "", "")
    else:
        provider_id = data["provider"]
        state = provider_state(data, provider_id)
        planner = (provider_id, state["model"].strip(), state["base_url"].rstrip("/"), state["key_env"])
    speech = stt_state(data)
    speech_recipient = (
        speech["provider"],
        speech["model"].strip(),
        speech["base_url"].rstrip("/"),
        speech["key_env"],
        speech["language"],
    )
    return planner, speech_recipient, bool(data["screen_consent"]), bool(data["audio_consent"])


def voice_privacy_allowed(current: dict, original: dict, *, fake: bool = False) -> bool:
    """Check that a recording still has its original recipients and consent."""
    snapshot = voice_privacy_snapshot(original, fake=fake)
    return snapshot == voice_privacy_snapshot(current, fake=fake) and snapshot[2] and snapshot[3]


def key_scope_is_active(data: dict, kind: str, provider_id: str, scope: str) -> bool:
    """Return whether a Keyring scope is the currently saved provider endpoint."""
    normalized = scope.strip().rstrip("/")
    if kind == "planner":
        return (
            data.get("provider") == provider_id
            and provider_state(data, provider_id)["base_url"].rstrip("/") == normalized
        )
    if kind == "stt":
        speech = stt_state(data)
        return speech["provider"] == provider_id and speech["base_url"].rstrip("/") == normalized
    raise ValueError("Unknown API key kind")


def _url(value: str, label: str, *, allow_empty: bool = False) -> None:
    validate_http_url(value, label, allow_empty=allow_empty)


def _capture(data: dict) -> dict:
    value = data.get("capture", {})
    ranges = {
        "fps": (0.5, 30.0),
        "jpeg_quality": (20, 100),
        "max_edge": (320, 7680),
        "frames_per_turn": (1, 8),
        "max_tokens": (128, 32768),
    }
    for key, (minimum, maximum) in ranges.items():
        number = value.get(key)
        if isinstance(number, bool) or not isinstance(number, (int, float)) or not minimum <= number <= maximum:
            raise ValueError(f"Capture {key} must be between {minimum} and {maximum}")
    return value


def validate(data: dict, *, fake: bool = False) -> None:
    if data.get("version") != CONFIG_VERSION:
        raise ValueError("Unsupported Waymoon settings version")
    if data.get("decider") not in ("local", "structured"):
        raise ValueError("Decider must be local or structured")
    if data.get("mode") not in ("dry-run", "background", "guide"):
        raise ValueError("Unknown Waymoon mode")
    if not isinstance(data.get("brain_port"), int) or not 1024 <= data["brain_port"] <= 65535:
        raise ValueError("Brain port must be between 1024 and 65535")
    _capture(data)
    if not fake:
        provider_id = data.get("provider", "")
        item = provider(provider_id)
        state = provider_state(data, provider_id)
        if not state["model"].strip() and provider_id != "fake":
            raise ValueError("Choose or enter a planner model")
        _url(state["base_url"], "Provider base URL", allow_empty=provider_id == "fake")
        if state["key_env"] and not ENV_NAME.match(state["key_env"]):
            raise ValueError("API key environment variable has an invalid name")
        if state["effort"] not in item.efforts:
            raise ValueError(f"Unsupported reasoning effort for {item.name}")
    speech = stt_state(data)
    speech_definition = stt_provider(speech["provider"])
    if speech["provider"] != "off":
        if speech["provider"] != "custom" and not speech["model"].strip():
            raise ValueError("Choose or enter a speech model")
        _url(speech["base_url"], "Speech base URL")
        if speech["key_env"] and not ENV_NAME.match(speech["key_env"]):
            raise ValueError("Speech API key environment variable has an invalid name")
    if speech["provider"] == "off" and speech_definition.requires_key:
        raise ValueError("Invalid speech provider")


def _atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False)
    try:
        with temporary:
            temporary.write(content)
        os.chmod(temporary.name, 0o600)
        os.replace(temporary.name, path)
    except OSError:
        Path(temporary.name).unlink(missing_ok=True)
        raise


def backend_toml(data: dict, *, fake: bool = False) -> str:
    """Return trusted backend config; it contains environment names, never keys."""
    validate(data, fake=fake)
    capture = data["capture"]
    spec = planner_spec(data, fake=fake)
    decider = data["decider"]
    if decider == "structured":
        decider = f"structured:{spec}"
    lines = [
        f"provider = {json.dumps(spec)}",
        f"decider = {json.dumps(decider)}",
        'stt = "off"',
        f"fps = {float(capture['fps'])}",
        f"jpeg_quality = {int(capture['jpeg_quality'])}",
        f"max_edge = {int(capture['max_edge'])}",
        f"frames_per_turn = {int(capture['frames_per_turn'])}",
        f"max_tokens = {int(capture['max_tokens'])}",
        f"data_dir = {json.dumps(data['data_dir'])}",
        f"runs_dir = {json.dumps(data['runs_dir'])}",
    ]
    tables: list[str] = []
    if not fake:
        provider_id = data["provider"]
        item = provider(provider_id)
        state = provider_state(data, provider_id)
        effort = state["effort"]
        if item.effort_field and effort:
            lines.append(f"{item.effort_field} = {json.dumps(effort)}")
        if item.vendor == "ollama" and effort not in ("", "none"):
            tables.append("[ollama]\nthink = true")
        if state["base_url"]:
            tables.append(f"[base_urls]\n{item.vendor} = {json.dumps(state['base_url'])}")
        if state["key_env"]:
            tables.append(f"[keys]\n{item.vendor} = {json.dumps(state['key_env'])}")
    return "\n".join(lines + ([""] if tables else []) + tables) + "\n"


class SettingsStore:
    def __init__(self, config_dir: Path | None = None, cache_dir: Path | None = None) -> None:
        self.config_dir = config_dir or Path(os.environ.get("WAYMOON_CONFIG_DIR", Path.home() / ".config/waymoon"))
        self.cache_dir = cache_dir or Path(os.environ.get("WAYMOON_CACHE_DIR", Path.home() / ".cache/waymoon"))
        self.path = self.config_dir / "settings.json"
        self.backend_path = self.config_dir / "backend.toml"
        self.data = load_settings(self.path)

    def save(self, data: dict | None = None) -> None:
        if data is not None:
            self.data = copy.deepcopy(data)
        validate(self.data)
        _atomic_write(self.path, json.dumps(self.data, indent=2, sort_keys=True) + "\n")
        _atomic_write(self.backend_path, backend_toml(self.data))

    def provider_state(self, provider_id: str) -> dict[str, str]:
        return provider_state(self.data, provider_id)

    def ensure_provider(self, provider_id: str) -> dict[str, str]:
        return ensure_provider(self.data, provider_id)

    def planner_spec(self, *, fake: bool = False) -> str:
        return planner_spec(self.data, fake=fake)

    def resolve_planner_key(self) -> tuple[str | None, str | None]:
        provider_id = self.data["provider"]
        state = self.provider_state(provider_id)
        return keyring.resolve("planner", provider_id, state["key_env"], scope=state["base_url"])

    def resolve_stt_key(self) -> tuple[str | None, str | None]:
        state = stt_state(self.data)
        return keyring.resolve("stt", state["provider"], state["key_env"], scope=state["base_url"])

    def backend_environment(self, *, fake: bool = False) -> dict[str, str]:
        validate(self.data, fake=fake)
        _atomic_write(self.backend_path, backend_toml(self.data, fake=fake))
        env = os.environ.copy()
        port = self.data["brain_port"]
        env["WAYMOON_CONFIG"] = str(self.backend_path)
        env["WAYMOON_BRAIN_PORT"] = str(port)
        env["WAYMOON_BRAIN_URL"] = f"ws://127.0.0.1:{port}/v1/session"
        if not fake:
            provider_id = self.data["provider"]
            state = self.provider_state(provider_id)
            secret, _ = keyring.resolve("planner", provider_id, state["key_env"], scope=state["base_url"])
            if secret and state["key_env"]:
                env[state["key_env"]] = secret
        return env
