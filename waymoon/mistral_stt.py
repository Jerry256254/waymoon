"""Small Mistral Voxtral speech-to-text client used by Waymoon.

Only the Python standard library is needed here.  The API key is read at call
time and is never written to a config file or included in logs.
"""

from __future__ import annotations

import io
import json
import os
import urllib.error
import urllib.request
import uuid
import wave
from pathlib import Path


DEFAULT_MODEL = "voxtral-mini-latest"
DEFAULT_BASE_URL = "https://api.mistral.ai/v1"


class MistralSTTError(RuntimeError):
    """Transcription could not be completed without exposing audio or keys."""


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


class MistralSTT:
    def __init__(
        self,
        api_key: str | None = None,
        *,
        model: str = DEFAULT_MODEL,
        base_url: str = DEFAULT_BASE_URL,
        language: str = "",
        timeout: float = 60.0,
    ) -> None:
        self.api_key = api_key if api_key is not None else os.environ.get("MISTRAL_API_KEY", "")
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.language = language.strip()
        self.timeout = timeout

    @property
    def key_missing(self) -> bool:
        return not bool(self.api_key)

    def transcribe_pcm(self, pcm: bytes, rate: int = 16000) -> str:
        return self.transcribe_wav(pcm_to_wav(pcm, rate))

    def transcribe_wav(self, wav: bytes | Path) -> str:
        if self.key_missing:
            raise MistralSTTError("MISTRAL_API_KEY is required for speech transcription.")
        content = wav.read_bytes() if isinstance(wav, Path) else wav
        if not content:
            raise MistralSTTError("The recording is empty.")
        fields = {"model": self.model}
        if self.language:
            fields["language"] = self.language
        body, boundary = _multipart(fields, "waymoon.wav", content)
        request = urllib.request.Request(
            f"{self.base_url}/audio/transcriptions",
            data=body,
            method="POST",
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "Accept": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            # Do not echo the response body: it can contain request data.
            raise MistralSTTError(f"Mistral transcription failed (HTTP {exc.code}).") from None
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise MistralSTTError("Mistral transcription could not be completed.") from exc
        if not isinstance(payload, dict):
            raise MistralSTTError("Mistral returned an unreadable response.")
        text = payload.get("text") or payload.get("transcription") or ""
        if not isinstance(text, str) or not text.strip():
            raise MistralSTTError("Mistral returned an empty transcript.")
        return text.strip()
