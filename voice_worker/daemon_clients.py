"""Persistent loopback clients for heavy acoustic models and the existing chat route."""

from __future__ import annotations

import io
import json
import re
import wave
from collections.abc import AsyncIterator
from contextlib import suppress
from typing import Any, Protocol

import httpx
import numpy as np


def pcm16_wav(pcm16: bytes, sample_rate: int = 16_000) -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm16)
    return output.getvalue()


class AcousticClient(Protocol):
    async def health(self) -> dict[str, Any]: ...

    async def warmup(self) -> dict[str, Any]: ...

    async def wake(self, pcm16: bytes) -> dict[str, Any]: ...

    async def vad(self, pcm16: bytes) -> dict[str, Any]: ...

    async def transcribe(self, pcm16: bytes, *, language: str, partial: bool) -> dict[str, Any]: ...

    async def synthesize(self, text: str, *, voice: str | None, speed: float) -> bytes: ...

    async def cancel(self) -> None: ...

    async def close(self) -> None: ...


class HeavyWorkerClient:
    """Reuses a single HTTP pool to the Python 3.12 model worker on port 8014."""

    def __init__(self, url: str, token: str = "", timeout: float = 180.0) -> None:
        self.url = url.rstrip("/")
        self.headers = {"X-Voice-Token": token} if token else {}
        self.client = httpx.AsyncClient(
            timeout=httpx.Timeout(timeout, connect=5.0),
            limits=httpx.Limits(max_connections=4, max_keepalive_connections=4),
        )

    async def health(self) -> dict[str, Any]:
        response = await self.client.get(f"{self.url}/health", headers=self.headers)
        response.raise_for_status()
        return dict(response.json())

    async def warmup(self) -> dict[str, Any]:
        response = await self.client.post(f"{self.url}/warmup", headers=self.headers)
        response.raise_for_status()
        return dict(response.json())

    async def wake(self, pcm16: bytes) -> dict[str, Any]:
        response = await self.client.post(
            f"{self.url}/wake",
            files={"audio": ("wake.wav", pcm16_wav(pcm16), "audio/wav")},
            headers=self.headers,
        )
        response.raise_for_status()
        return dict(response.json())

    async def vad(self, pcm16: bytes) -> dict[str, Any]:
        response = await self.client.post(
            f"{self.url}/vad",
            files={"audio": ("vad.wav", pcm16_wav(pcm16), "audio/wav")},
            headers=self.headers,
        )
        response.raise_for_status()
        return dict(response.json())

    async def transcribe(self, pcm16: bytes, *, language: str = "auto", partial: bool = False) -> dict[str, Any]:
        response = await self.client.post(
            f"{self.url}/transcribe",
            files={"audio": ("utterance.wav", pcm16_wav(pcm16), "audio/wav")},
            data={"language": language, "partial": str(partial).lower()},
            headers=self.headers,
        )
        response.raise_for_status()
        payload = dict(response.json())
        payload["final"] = not partial
        return payload

    async def synthesize(self, text: str, *, voice: str | None = None, speed: float = 1.0) -> bytes:
        data: dict[str, str | float] = {"text": text, "speed": speed}
        if voice:
            data["voice"] = voice
        response = await self.client.post(f"{self.url}/synthesize", data=data, headers=self.headers)
        response.raise_for_status()
        if not response.content.startswith(b"RIFF"):
            raise RuntimeError("voice worker returned invalid WAV audio")
        return response.content

    async def cancel(self) -> None:
        with suppress(httpx.HTTPError):
            await self.client.post(f"{self.url}/cancel", headers=self.headers)

    async def close(self) -> None:
        await self.client.aclose()


class ChatStreamClient:
    """Streams the existing backend RuntimeManager route; never invokes Ollama directly."""

    _PHRASE_END = re.compile(r"(?<=[.!?।])\s+|\n+")

    def __init__(self, url: str, timeout: float = 180.0) -> None:
        self.url = url.rstrip("/")
        self.client = httpx.AsyncClient(
            timeout=httpx.Timeout(timeout, connect=5.0),
            limits=httpx.Limits(max_connections=2, max_keepalive_connections=2),
        )
        self._active_response: httpx.Response | None = None

    async def stream(
        self,
        *,
        request_id: str,
        conversation_id: str,
        messages: list[dict[str, str]],
        personality: str,
    ) -> AsyncIterator[dict[str, Any]]:
        payload = {
            "request_id": request_id,
            "messages": messages,
            "stream": True,
            "idempotent": True,
            "metadata": {
                "source": "voice-chat",
                "session_id": conversation_id,
                "user_id": "local-voice-daemon",
                "voice_personality": personality,
                "execution_profile": "voice-fast",
            },
            "privacy_classification": "PRIVATE",
        }
        async with self.client.stream(
            "POST", f"{self.url}/api/v1/ai/inference/local/stream", json=payload
        ) as response:
            self._active_response = response
            try:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if not line.strip():
                        continue
                    value = json.loads(line)
                    if not isinstance(value, dict):
                        raise RuntimeError("invalid backend stream event")
                    yield value
            finally:
                if self._active_response is response:
                    self._active_response = None

    async def cancel(self) -> None:
        response, self._active_response = self._active_response, None
        if response is not None:
            await response.aclose()

    async def close(self) -> None:
        await self.cancel()
        await self.client.aclose()


class PhraseAssembler:
    """Creates stable, meaningful phrases while generation is still running."""

    _PHRASE_END = re.compile(r"(?<=[.!?।])\s+|\n+")

    def __init__(self, minimum_characters: int = 36, maximum_characters: int = 220) -> None:
        self.minimum_characters = minimum_characters
        self.maximum_characters = maximum_characters
        self.buffer = ""
        self.in_code = False

    @staticmethod
    def speech_safe(text: str) -> str:
        text = re.sub(r"```[\s\S]*?```", " I displayed the code on screen. ", text)
        text = re.sub(r"https?://\S+", " a link ", text)
        text = re.sub(r"(?m)^\s*(?:Traceback|File \"|\w*Error:).*$", "", text)
        text = re.sub(r"[`*_#>|]", " ", text)
        return " ".join(text.split())

    def feed(self, token: str) -> list[str]:
        self.buffer += token
        phrases: list[str] = []
        if self.buffer.count("```") % 2:
            self.in_code = True
            return phrases
        self.in_code = False
        while len(self.buffer) >= self.minimum_characters:
            match = self._PHRASE_END.search(self.buffer)
            if match is None and len(self.buffer) < self.maximum_characters:
                break
            boundary = match.end() if match is not None else self.buffer.rfind(" ", 0, self.maximum_characters)
            if boundary <= 0:
                boundary = min(len(self.buffer), self.maximum_characters)
            phrase, self.buffer = self.buffer[:boundary], self.buffer[boundary:]
            safe = self.speech_safe(phrase)
            if safe:
                phrases.append(safe)
        return phrases

    def finish(self) -> list[str]:
        safe = self.speech_safe(self.buffer)
        self.buffer = ""
        self.in_code = False
        return [safe] if safe else []


def audio_rms(pcm16: bytes) -> float:
    samples = np.frombuffer(pcm16, dtype=np.int16).astype(np.float32) / 32768
    return float(np.sqrt(np.mean(np.square(samples)))) if samples.size else 0.0
