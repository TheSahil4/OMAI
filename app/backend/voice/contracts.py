"""Voice state, request, and health contracts."""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class VoiceModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class VoiceState(StrEnum):
    DISABLED = "DISABLED"
    PERMISSION_PENDING = "PERMISSION_PENDING"
    IDLE = "IDLE"
    WAKE_LISTENING = "WAKE_LISTENING"
    WAKE_DETECTED = "WAKE_DETECTED"
    SPEECH_DETECTED = "SPEECH_DETECTED"
    CAPTURING = "CAPTURING"
    TRANSCRIBING = "TRANSCRIBING"
    THINKING = "THINKING"
    SPEAKING = "SPEAKING"
    INTERRUPTED = "INTERRUPTED"
    DEGRADED = "DEGRADED"
    ERROR = "ERROR"


class TranscriptionResult(VoiceModel):
    transcript: str
    language: str | None = None
    language_probability: float | None = Field(default=None, ge=0, le=1)
    duration_seconds: float | None = Field(default=None, ge=0)
    timestamps: tuple[tuple[float, float, str], ...] = ()
    final: bool = True


class SynthesisResult(VoiceModel):
    audio: bytes
    sample_rate: int
    content_type: str = "audio/wav"


class VoiceHealth(VoiceModel):
    voice_service: str
    wake_word: str
    vad: str
    stt: str
    tts: str
    audio_device: str
    state: VoiceState
    queue_depth: int = 0
    resource_mode: str = "CPU_FIRST"


class VoiceSessionRequest(VoiceModel):
    session_id: str = Field(min_length=1, max_length=128)
    enabled: bool


class VoiceConfiguration(VoiceModel):
    wake_word_enabled: bool = False
    wake_word_phrase: str = Field(default="Hey LiveKit", min_length=1, max_length=64)
    wake_word_threshold: float = Field(default=0.6, ge=0, le=1)
    language: str | None = Field(default=None, pattern="^(en|hi|auto)$")
    tts_voice: str = Field(default="af_heart", min_length=1, max_length=64)
