"""Speech-to-text clients used by Waymoon.

Only the Python standard library is needed. API keys come from the environment
or GNOME Keyring and are never written to configuration files or logs.
"""

from __future__ import annotations

import io
import json
import urllib.error
import urllib.parse
import urllib.request
import uuid
import wave
from dataclasses import dataclass
from pathlib import Path

import keyring
from urls import validate_http_url


DEFAULT_MODEL = "voxtral-mini-latest"
DEFAULT_BASE_URL = "https://api.mistral.ai/v1"


class MistralSTTError(RuntimeError):
    """Transcription failed without exposing audio or keys."""


STTError = MistralSTTError


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def _open(request: urllib.request.Request, timeout: float):
    return _OPENER.open(request, timeout=timeout)


@dataclass(frozen=True)
class STTProvider:
    id: str
    name: str
    base_url: str
    model: str
    key_env: str
    path: str
    response: str = "openai"
    requires_key: bool = True

    def endpoint(self, base_url: str) -> str:
        return f"{base_url.rstrip('/')}{self.path}"


STT_PROVIDERS = (
    STTProvider(
        "mistral", "Mistral Voxtral", DEFAULT_BASE_URL, DEFAULT_MODEL, "MISTRAL_API_KEY", "/audio/transcriptions"
    ),
    STTProvider(
        "openai",
        "OpenAI",
        "https://api.openai.com/v1",
        "gpt-4o-mini-transcribe",
        "OPENAI_API_KEY",
        "/audio/transcriptions",
    ),
    STTProvider(
        "deepgram", "Deepgram", "https://api.deepgram.com/v1", "nova-2", "DEEPGRAM_API_KEY", "/listen", "deepgram"
    ),
    STTProvider(
        "custom",
        "Custom transcription URL",
        "http://localhost:8000/v1",
        "",
        "OPENAI_COMPATIBLE_API_KEY",
        "/audio/transcriptions",
        requires_key=False,
    ),
    STTProvider("off", "Off", "", "", "", "", "off", False),
)


def stt_provider(provider_id: str) -> STTProvider:
    for item in STT_PROVIDERS:
        if item.id == provider_id:
            return item
    raise ValueError(f"Unknown speech provider: {provider_id}")


def pcm_to_wav(pcm: bytes, rate: int) -> bytes:
    if rate <= 0:
        raise ValueError("sample rate must be positive")
    if len(pcm) % 2:
        raise ValueError("PCM16 audio must contain whole samples")
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(pcm)
    return output.getvalue()


def _multipart(fields: dict[str, str], filename: str, content: bytes) -> tuple[bytes, str]:
    boundary = "----Waymoon" + uuid.uuid4().hex
    chunks: list[bytes] = []
    for name, value in fields.items():
        chunks.extend(
            [
                f"--{boundary}\r\n".encode(),
                f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode(),
                value.encode("utf-8"),
                b"\r\n",
            ]
        )
    chunks.extend(
        [
            f"--{boundary}\r\n".encode(),
            f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'.encode(),
            b"Content-Type: audio/wav\r\n\r\n",
            content,
            b"\r\n",
            f"--{boundary}--\r\n".encode(),
        ]
    )
    return b"".join(chunks), boundary


def _transcript(payload: object, response: str, provider: str) -> str:
    if response == "deepgram":
        try:
            text = payload["results"]["channels"][0]["alternatives"][0]["transcript"]  # type: ignore[index]
        except (KeyError, IndexError, TypeError):
            text = ""
    elif isinstance(payload, dict):
        text = payload.get("text") or payload.get("transcription") or ""
    else:
        text = ""
    if not isinstance(text, str) or not text.strip():
        raise MistralSTTError(f"{provider} returned an empty or unreadable transcript.")
    return text.strip()


class SpeechToText:
    def __init__(
        self,
        provider: str = "mistral",
        api_key: str | None = None,
        *,
        model: str | None = None,
        base_url: str | None = None,
        key_env: str | None = None,
        language: str = "",
        timeout: float = 60.0,
    ) -> None:
        self.definition = stt_provider(provider)
        self.provider = provider
        self.model = self.definition.model if model is None else model.strip()
        self.base_url = (self.definition.base_url if base_url is None else base_url).rstrip("/")
        self.key_env = self.definition.key_env if key_env is None else key_env.strip()
        self.language = language.strip()
        self.timeout = timeout
        if api_key is None:
            self.api_key, self.key_source = keyring.resolve("stt", provider, self.key_env, scope=self.base_url)
            self.api_key = self.api_key or ""
        else:
            self.api_key = api_key
            self.key_source = "explicit" if api_key else None

    @property
    def key_missing(self) -> bool:
        return self.definition.requires_key and not bool(self.api_key)

    def transcribe_pcm(self, pcm: bytes, rate: int = 16000) -> str:
        return self.transcribe_wav(pcm_to_wav(pcm, rate))

    def transcribe_wav(self, wav: bytes | Path) -> str:
        if self.provider == "off":
            raise MistralSTTError("Speech transcription is disabled in Settings.")
        content = wav.read_bytes() if isinstance(wav, Path) else wav
        if not content:
            raise MistralSTTError("The recording is empty.")
        if not self.base_url:
            raise MistralSTTError("A transcription base URL is required.")
        try:
            validate_http_url(self.base_url, "Speech base URL")
        except ValueError as exc:
            raise MistralSTTError(str(exc)) from None
        if self.key_missing:
            raise MistralSTTError(f"{self.key_env} or a GNOME Keyring key is required for {self.definition.name}.")

        headers = {"Accept": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        url = self.definition.endpoint(self.base_url)
        if self.definition.response == "deepgram":
            query = {"model": self.model}
            if self.language:
                query["language"] = self.language
            url += "?" + urllib.parse.urlencode(query)
            data: bytes = content
            headers["Content-Type"] = "audio/wav"
        else:
            fields = {"model": self.model} if self.model else {}
            if self.language:
                fields["language"] = self.language
            data, boundary = _multipart(fields, "waymoon.wav", content)
            headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
        request = urllib.request.Request(url, data=data, method="POST", headers=headers)
        try:
            with _open(request, self.timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            # Do not echo or retain the response body: it can contain request data.
            code = exc.code
            exc.close()
            if 300 <= code < 400:
                raise MistralSTTError(
                    f"{self.definition.name} endpoint redirected (HTTP {code}); use the final URL in Settings."
                ) from None
            raise MistralSTTError(f"{self.definition.name} transcription failed (HTTP {code}).") from None
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise MistralSTTError(f"{self.definition.name} transcription could not be completed.") from exc
        return _transcript(payload, self.definition.response, self.definition.name)


class MistralSTT(SpeechToText):
    """Backward-compatible name for the original Mistral-only frontend."""

    def __init__(
        self,
        api_key: str | None = None,
        *,
        model: str = DEFAULT_MODEL,
        base_url: str = DEFAULT_BASE_URL,
        language: str = "",
        timeout: float = 60.0,
    ) -> None:
        super().__init__(
            "mistral",
            api_key,
            model=model,
            base_url=base_url,
            key_env="MISTRAL_API_KEY",
            language=language,
            timeout=timeout,
        )
