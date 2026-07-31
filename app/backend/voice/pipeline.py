"""Lazy, bounded local acoustic pipeline with truthful degradation."""

import asyncio
import io
import re
import time
import wave
from collections import deque
from pathlib import Path
from typing import Any

import httpx
import numpy as np

from app.backend.core.config import Settings
from app.backend.voice.contracts import SynthesisResult, TranscriptionResult, VoiceHealth, VoiceState


class InvalidVoiceTransitionError(RuntimeError):
    pass


class VoiceSessionState:
    _TRANSITIONS = {
        VoiceState.DISABLED: {VoiceState.PERMISSION_PENDING, VoiceState.IDLE, VoiceState.DEGRADED},
        VoiceState.PERMISSION_PENDING: {VoiceState.IDLE, VoiceState.DISABLED, VoiceState.ERROR},
        VoiceState.IDLE: {VoiceState.WAKE_LISTENING, VoiceState.CAPTURING, VoiceState.DISABLED, VoiceState.DEGRADED},
        VoiceState.WAKE_LISTENING: {VoiceState.WAKE_DETECTED, VoiceState.DISABLED, VoiceState.DEGRADED},
        VoiceState.WAKE_DETECTED: {VoiceState.SPEECH_DETECTED, VoiceState.CAPTURING, VoiceState.IDLE},
        VoiceState.SPEECH_DETECTED: {VoiceState.CAPTURING, VoiceState.INTERRUPTED},
        VoiceState.CAPTURING: {VoiceState.TRANSCRIBING, VoiceState.IDLE, VoiceState.ERROR},
        VoiceState.TRANSCRIBING: {VoiceState.THINKING, VoiceState.IDLE, VoiceState.ERROR},
        VoiceState.THINKING: {VoiceState.SPEAKING, VoiceState.IDLE, VoiceState.ERROR},
        VoiceState.SPEAKING: {VoiceState.INTERRUPTED, VoiceState.IDLE, VoiceState.ERROR},
        VoiceState.INTERRUPTED: {VoiceState.CAPTURING, VoiceState.IDLE},
        VoiceState.DEGRADED: {VoiceState.IDLE, VoiceState.DISABLED},
        VoiceState.ERROR: {VoiceState.IDLE, VoiceState.DISABLED},
    }

    def __init__(self) -> None:
        self.state = VoiceState.DISABLED

    def transition(self, target: VoiceState) -> None:
        if target != self.state and target not in self._TRANSITIONS[self.state]:
            raise InvalidVoiceTransitionError(f"{self.state} -> {target}")
        self.state = target


class VoiceActivityDetector:
    """Streaming CPU VAD; Silero is lazy while deterministic energy gating remains available."""

    def __init__(self, threshold: float, min_speech_ms: int, silence_ms: int, sample_rate: int) -> None:
        self.threshold = threshold
        self.min_frames = max(1, min_speech_ms // 32)
        self.silence_frames = max(1, silence_ms // 32)
        self.sample_rate = sample_rate
        self.speech_frames = 0
        self.quiet_frames = 0
        self.speaking = False
        self.pre_buffer: deque[bytes] = deque(maxlen=10)
        self._silero_available = False
        try:
            import silero_vad  # type: ignore[import-untyped]  # noqa: F401

            self._silero_available = True
        except ImportError:
            pass

    @property
    def ready(self) -> bool:
        return self._silero_available

    def process(self, pcm16: bytes) -> str | None:
        self.pre_buffer.append(pcm16)
        samples = np.frombuffer(pcm16, dtype=np.int16).astype(np.float32) / 32768
        energy = float(np.sqrt(np.mean(np.square(samples)))) if samples.size else 0
        speech = energy >= max(0.005, self.threshold * 0.05)
        if speech:
            self.speech_frames += 1
            self.quiet_frames = 0
            if not self.speaking and self.speech_frames >= self.min_frames:
                self.speaking = True
                return "START"
        else:
            self.quiet_frames += 1
            if self.speaking and self.quiet_frames >= self.silence_frames:
                self.speaking = False
                self.speech_frames = 0
                return "END"
            if not self.speaking:
                self.speech_frames = 0
        return None


class LiveKitWakeWordProvider:
    def __init__(self, model_path: Path | None, threshold: float, cooldown: float) -> None:
        self.model_path, self.threshold, self.cooldown = model_path, threshold, cooldown
        self._model: Any = None
        self._last_detection = 0.0

    def load(self) -> bool:
        if self.model_path is None or not self.model_path.is_file():
            return False
        from livekit.wakeword import WakeWordModel  # type: ignore[import-untyped]

        self._model = WakeWordModel(models=[str(self.model_path)])
        return True

    def detect(self, audio: np.ndarray) -> tuple[bool, float]:
        if self._model is None and not self.load():
            return False, 0.0
        scores = self._model.predict(audio)
        score = max(float(value) for value in scores.values())
        now = time.monotonic()
        detected = score >= self.threshold and now - self._last_detection >= self.cooldown
        if detected:
            self._last_detection = now
        return detected, score


class FasterWhisperSTTProvider:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._model: Any = None
        self._lock = asyncio.Lock()

    @property
    def model_available(self) -> bool:
        path = Path(self.settings.voice_whisper_model)
        return path.is_dir() or not self.settings.voice_model_local_files_only

    def _load(self) -> Any:
        if self._model is None:
            if not self.model_available:
                raise FileNotFoundError("Whisper model is not available locally")
            from faster_whisper import WhisperModel  # type: ignore[import-untyped]

            self._model = WhisperModel(
                self.settings.voice_whisper_model,
                device=self.settings.voice_whisper_device,
                compute_type=self.settings.voice_whisper_compute_type,
                local_files_only=self.settings.voice_model_local_files_only,
            )
        return self._model

    async def transcribe(self, audio: bytes, language: str | None = None, timeout: float = 120) -> TranscriptionResult:
        async with self._lock:

            def run() -> TranscriptionResult:
                segments, info = self._load().transcribe(
                    io.BytesIO(audio),
                    language=None if language in {None, "auto"} else language,
                    word_timestamps=True,
                    vad_filter=True,
                )
                values = list(segments)
                text = " ".join(item.text.strip() for item in values).strip()
                return TranscriptionResult(
                    transcript=text,
                    language=info.language,
                    language_probability=info.language_probability,
                    duration_seconds=getattr(info, "duration", None),
                    timestamps=tuple((item.start, item.end, item.text.strip()) for item in values),
                )

            return await asyncio.wait_for(asyncio.to_thread(run), timeout)

    async def unload(self) -> None:
        self._model = None


class KokoroTTSProvider:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._engine: Any = None
        self._cancel = asyncio.Event()

    @property
    def model_available(self) -> bool:
        return bool(self.settings.voice_kokoro_model and self.settings.voice_kokoro_model.is_file())

    async def synthesize(self, text: str, voice: str | None = None, speed: float = 1.0) -> SynthesisResult:
        if len(text) > self.settings.voice_max_tts_characters:
            raise ValueError("TTS text is too large")
        if re.search(r"(?i)(api[_-]?key|password|token|secret)\s*[:=]", text):
            raise ValueError("sensitive content cannot be spoken")
        if not self.model_available:
            raise FileNotFoundError("Kokoro model is not available locally")
        self._cancel.clear()

        def run() -> SynthesisResult:
            from kokoro import KPipeline  # type: ignore[import-not-found]

            if self._engine is None:
                self._engine = KPipeline(lang_code="a")
            chunks: list[np.ndarray] = []
            for _, _, audio in self._engine(
                text.replace("```", " code block "),
                voice=voice or self.settings.voice_kokoro_voice,
                speed=speed,
            ):
                if self._cancel.is_set():
                    raise asyncio.CancelledError
                chunks.append(np.asarray(audio, dtype=np.float32))
            samples = np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)
            buffer = io.BytesIO()
            with wave.open(buffer, "wb") as output:
                output.setnchannels(1)
                output.setsampwidth(2)
                output.setframerate(24_000)
                output.writeframes((np.clip(samples, -1, 1) * 32767).astype(np.int16).tobytes())
            return SynthesisResult(audio=buffer.getvalue(), sample_rate=24_000)

        return await asyncio.to_thread(run)

    def cancel(self) -> None:
        self._cancel.set()


class VoicePipelineManager:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.session = VoiceSessionState()
        self.vad = VoiceActivityDetector(
            settings.voice_vad_threshold,
            settings.voice_min_speech_ms,
            settings.voice_silence_ms,
            settings.voice_sample_rate,
        )
        self.wakeword = LiveKitWakeWordProvider(
            settings.voice_wakeword_model, settings.voice_wakeword_threshold, settings.voice_wakeword_cooldown_seconds
        )
        self.stt = FasterWhisperSTTProvider(settings)
        self.tts = KokoroTTSProvider(settings)
        self._queue = asyncio.Semaphore(settings.voice_queue_size)
        self._active: asyncio.Task[Any] | None = None

    def _worker_headers(self) -> dict[str, str]:
        token = self.settings.voice_worker_api_token
        return {"X-Voice-Token": token.get_secret_value()} if token else {}

    async def _worker_transcribe(self, audio: bytes, language: str | None) -> TranscriptionResult:
        async with httpx.AsyncClient(timeout=self.settings.voice_worker_timeout_seconds) as client:
            response = await client.post(
                f"{self.settings.voice_worker_url}/transcribe",
                files={"audio": ("utterance.wav", audio, "audio/wav")},
                data={"language": language or "auto"},
                headers=self._worker_headers(),
            )
            response.raise_for_status()
            return TranscriptionResult.model_validate(response.json())

    async def _worker_synthesize(self, text: str, voice: str | None, speed: float) -> SynthesisResult:
        async with httpx.AsyncClient(timeout=self.settings.voice_worker_timeout_seconds) as client:
            response = await client.post(
                f"{self.settings.voice_worker_url}/synthesize",
                data={"text": text, "voice": voice or self.settings.voice_kokoro_voice, "speed": speed},
                headers=self._worker_headers(),
            )
            response.raise_for_status()
            return SynthesisResult(
                audio=response.content,
                sample_rate=int(response.headers.get("X-Sample-Rate", "24000")),
            )

    async def analyze_audio(self, endpoint: str, audio: bytes) -> dict[str, Any]:
        if endpoint not in {"vad", "wake"}:
            raise ValueError("unsupported audio analysis")
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(
                f"{self.settings.voice_worker_url}/{endpoint}",
                files={"audio": ("frame.wav", audio, "audio/wav")},
                headers=self._worker_headers(),
            )
            response.raise_for_status()
            return dict(response.json())

    async def warmup(self) -> bool:
        if not self.settings.voice_worker_enabled:
            return self.health().voice_service == "READY"
        async with httpx.AsyncClient(timeout=self.settings.voice_worker_timeout_seconds) as client:
            response = await client.post(
                f"{self.settings.voice_worker_url}/warmup",
                headers=self._worker_headers(),
            )
            response.raise_for_status()
            return str(response.json().get("status", "")) == "READY"

    async def transcribe(self, audio: bytes, language: str | None = None) -> TranscriptionResult:
        if len(audio) > self.settings.voice_max_audio_bytes:
            raise ValueError("audio payload exceeds configured limit")
        if self._active is not None and not self._active.done():
            raise RuntimeError("voice inference already active")
        self.session.transition(
            VoiceState.TRANSCRIBING if self.session.state == VoiceState.CAPTURING else VoiceState.IDLE
        )
        async with self._queue:
            operation = (
                self._worker_transcribe(audio, language)
                if self.settings.voice_worker_enabled
                else self.stt.transcribe(audio, language)
            )
            task = asyncio.create_task(operation)
            self._active = task
            try:
                return await task
            finally:
                self._active = None
                self.session.state = VoiceState.IDLE

    async def synthesize(self, text: str, voice: str | None = None, speed: float = 1.0) -> SynthesisResult:
        self.session.state = VoiceState.SPEAKING
        try:
            if self.settings.voice_worker_enabled:
                return await self._worker_synthesize(text, voice, speed)
            return await self.tts.synthesize(text, voice, speed)
        finally:
            self.session.state = VoiceState.IDLE

    async def cancel(self) -> bool:
        self.tts.cancel()
        if self.settings.voice_worker_enabled:
            try:
                async with httpx.AsyncClient(timeout=5) as client:
                    await client.post(f"{self.settings.voice_worker_url}/cancel", headers=self._worker_headers())
            except httpx.HTTPError:
                pass
        if self._active is not None and not self._active.done():
            self._active.cancel()
            self.session.state = VoiceState.INTERRUPTED
            return True
        if self.session.state == VoiceState.SPEAKING:
            self.session.state = VoiceState.INTERRUPTED
            return True
        return False

    def health(self) -> VoiceHealth:
        if self.settings.voice_worker_enabled:
            try:
                response = httpx.get(
                    f"{self.settings.voice_worker_url}/health", headers=self._worker_headers(), timeout=2
                )
                response.raise_for_status()
                worker = response.json()
                ready = all(worker.get(key) == "READY" for key in ("worker", "vad", "stt", "tts"))
                return VoiceHealth(
                    voice_service="READY" if ready else "DEGRADED",
                    wake_word=str(worker.get("wake_word", "DISABLED")),
                    vad=str(worker.get("vad", "DEGRADED")),
                    stt=str(worker.get("stt", "DEGRADED")),
                    tts=str(worker.get("tts", "DEGRADED")),
                    audio_device="LOCAL_DAEMON" if self.settings.voice_daemon_enabled else "BROWSER",
                    state=self.session.state,
                    queue_depth=1 if self._active else 0,
                )
            except (httpx.HTTPError, ValueError):
                return VoiceHealth(
                    voice_service="DEGRADED",
                    wake_word="DISABLED",
                    vad="DEGRADED",
                    stt="DEGRADED",
                    tts="DEGRADED",
                    audio_device="LOCAL_DAEMON" if self.settings.voice_daemon_enabled else "BROWSER",
                    state=self.session.state,
                )
        wake = "READY" if self.wakeword.load() else "DISABLED"
        stt = "READY" if self.stt.model_available else "DEGRADED"
        tts = "READY" if self.tts.model_available else "DEGRADED"
        overall = (
            "READY"
            if self.settings.voice_enabled and self.vad.ready and stt == "READY" and tts == "READY"
            else "DEGRADED"
        )
        return VoiceHealth(
            voice_service=overall,
            wake_word=wake,
            vad="READY" if self.vad.ready else "DEGRADED",
            stt=stt,
            tts=tts,
            audio_device="LOCAL_DAEMON" if self.settings.voice_daemon_enabled else "BROWSER",
            state=self.session.state,
            queue_depth=1 if self._active else 0,
        )

    async def shutdown(self) -> None:
        await self.cancel()
        await self.stt.unload()
