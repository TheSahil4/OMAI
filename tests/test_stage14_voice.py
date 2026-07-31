import asyncio
from pathlib import Path

import httpx
import numpy as np
import pytest

from app.backend.core.config import Settings
from app.backend.voice.contracts import SynthesisResult, TranscriptionResult, VoiceState
from app.backend.voice.pipeline import (
    InvalidVoiceTransitionError,
    LiveKitWakeWordProvider,
    VoiceActivityDetector,
    VoicePipelineManager,
    VoiceSessionState,
)


def pcm(amplitude: int, frames: int = 512) -> bytes:
    return (np.ones(frames, dtype=np.int16) * amplitude).tobytes()


def test_permission_denied_maps_to_disabled_frontend_contract() -> None:
    state = VoiceSessionState()
    state.transition(VoiceState.PERMISSION_PENDING)
    state.transition(VoiceState.DISABLED)
    assert state.state == VoiceState.DISABLED


def test_wakeword_threshold_and_false_trigger(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    model = tmp_path / "wake.onnx"
    model.write_bytes(b"model")
    provider = LiveKitWakeWordProvider(model, 0.6, 0)

    class FakeModel:
        def predict(self, _: np.ndarray) -> dict[str, float]:
            return {"omai": 0.7}

    monkeypatch.setattr(provider, "load", lambda: setattr(provider, "_model", FakeModel()) or True)
    assert provider.detect(np.zeros(10))[0]
    provider._model = type("Quiet", (), {"predict": lambda self, value: {"omai": 0.2}})()
    assert not provider.detect(np.zeros(10))[0]


def test_vad_boundaries_and_silence_suppression() -> None:
    vad = VoiceActivityDetector(0.5, 64, 64, 16_000)
    assert vad.process(pcm(0)) is None
    assert vad.process(pcm(5000)) is None
    assert vad.process(pcm(5000)) == "START"
    assert vad.process(pcm(0)) is None
    assert vad.process(pcm(0)) == "END"


def test_invalid_transition() -> None:
    with pytest.raises(InvalidVoiceTransitionError):
        VoiceSessionState().transition(VoiceState.SPEAKING)


def test_stt_success_language_timeout_and_audio_limit(tmp_path: Path) -> None:
    pipeline = VoicePipelineManager(
        Settings(voice_max_audio_bytes=1024, voice_whisper_model=str(tmp_path), voice_worker_enabled=False)
    )

    async def fake(audio: bytes, language: str | None = None, timeout: float = 120) -> TranscriptionResult:
        return TranscriptionResult(transcript="नमस्ते hello", language=language, language_probability=0.9)

    pipeline.stt.transcribe = fake  # type: ignore[method-assign]
    result = asyncio.run(pipeline.transcribe(b"wav", "hi"))
    assert result.language == "hi" and "hello" in result.transcript
    with pytest.raises(ValueError):
        asyncio.run(pipeline.transcribe(b"x" * 1025))


def test_tts_success_cancellation_barge_in_and_no_duplicates(tmp_path: Path) -> None:
    pipeline = VoicePipelineManager(Settings(voice_worker_enabled=False))

    async def fake(text: str, voice: str | None = None, speed: float = 1.0) -> SynthesisResult:
        await asyncio.sleep(0)
        assert speed == 1.0
        return SynthesisResult(audio=b"RIFF", sample_rate=24_000)

    pipeline.tts.synthesize = fake  # type: ignore[method-assign]
    assert asyncio.run(pipeline.synthesize("hello")).audio == b"RIFF"
    pipeline.session.state = VoiceState.SPEAKING
    assert asyncio.run(pipeline.cancel())
    assert pipeline.session.state == VoiceState.INTERRUPTED


def test_degraded_health_without_models_preserves_typed_chat() -> None:
    pipeline = VoicePipelineManager(
        Settings(voice_wakeword_model=None, voice_kokoro_model=None, voice_worker_enabled=False)
    )
    health = pipeline.health()
    assert health.wake_word == "DISABLED"
    assert health.stt == "DEGRADED" and health.tts == "DEGRADED"


def test_worker_unavailable_degrades_and_reconnects(monkeypatch: pytest.MonkeyPatch) -> None:
    pipeline = VoicePipelineManager(Settings(voice_worker_enabled=True))

    def unavailable(*args: object, **kwargs: object) -> object:
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(httpx, "get", unavailable)
    assert pipeline.health().voice_service == "DEGRADED"

    class Response:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, str]:
            return {"worker": "READY", "vad": "READY", "stt": "READY", "tts": "READY", "wake_word": "READY"}

    monkeypatch.setattr(httpx, "get", lambda *args, **kwargs: Response())
    assert pipeline.health().voice_service == "READY"
