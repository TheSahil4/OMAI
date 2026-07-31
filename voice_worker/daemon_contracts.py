"""Contracts shared by the always-on Python 3.12 voice daemon."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import StrEnum
from time import monotonic
from typing import Any
from uuid import uuid4


class DaemonState(StrEnum):
    STARTING = "STARTING"
    ALWAYS_ON_WAKE_MODE = "ALWAYS_ON_WAKE_MODE"
    WAKE_DETECTED = "WAKE_DETECTED"
    LISTENING = "LISTENING"
    TRANSCRIBING = "TRANSCRIBING"
    ROUTING = "ROUTING"
    GENERATING = "GENERATING"
    SPEAKING = "SPEAKING"
    INTERRUPTED = "INTERRUPTED"
    ACTIVE_CONVERSATION = "ACTIVE_CONVERSATION"
    SLEEPING = "SLEEPING"
    DISABLED = "DISABLED"
    DEGRADED = "DEGRADED"
    RECOVERING = "RECOVERING"
    ERROR = "ERROR"
    SHUTTING_DOWN = "SHUTTING_DOWN"


class ControlCommand(StrEnum):
    ENABLE = "enable"
    DISABLE = "disable"
    WAKE = "wake"
    SLEEP = "sleep"
    STAY_AWAKE = "stay_awake"
    STOP_SPEAKING = "stop_speaking"
    PAUSE = "pause"
    CONTINUE = "continue"
    REPLAY = "replay"
    OPEN_DASHBOARD = "open_dashboard"
    SET_PERSONALITY = "set_personality"
    SET_CONVERSATION_TIMEOUT = "set_conversation_timeout"
    SET_INPUT_DEVICE = "set_input_device"
    SET_OUTPUT_DEVICE = "set_output_device"
    TEST_MICROPHONE = "test_microphone"
    TEST_SPEAKER = "test_speaker"
    QUIT = "quit"


class QueueOverflowPolicy(StrEnum):
    DROP_OLDEST = "DROP_OLDEST"
    REJECT_NEW = "REJECT_NEW"


@dataclass(frozen=True, slots=True)
class AudioFrame:
    pcm16: bytes
    sequence: int
    monotonic_ms: float
    sample_rate: int = 16_000
    channels: int = 1


@dataclass(frozen=True, slots=True)
class SpeakRequest:
    interaction_id: str
    generation_id: str
    sequence: int
    text: str
    voice: str | None = None
    speed: float = 1.0
    final: bool = False


@dataclass(frozen=True, slots=True)
class DaemonEvent:
    type: str
    state: DaemonState
    payload: dict[str, Any] = field(default_factory=dict)
    interaction_id: str | None = None
    generation_id: str | None = None
    event_id: str = field(default_factory=lambda: str(uuid4()))
    monotonic_ms: float = field(default_factory=lambda: monotonic() * 1_000)

    def as_dict(self) -> dict[str, Any]:
        value = asdict(self)
        value["state"] = self.state.value
        return value


@dataclass(slots=True)
class QueueMetrics:
    capacity: int
    depth: int = 0
    enqueued: int = 0
    dequeued: int = 0
    dropped: int = 0
    rejected_stale: int = 0
    timeouts: int = 0
    max_depth: int = 0
    total_wait_ms: float = 0.0

    def as_dict(self) -> dict[str, int | float]:
        return asdict(self)


@dataclass(slots=True)
class InteractionTimeline:
    interaction_id: str
    generation_id: str
    conversation_id: str
    timestamps: dict[str, float] = field(default_factory=dict)
    counters: dict[str, int | float | str | bool | None] = field(default_factory=dict)

    def mark(self, name: str, value: float | None = None) -> None:
        self.timestamps[name] = monotonic() * 1_000 if value is None else value

    def safe_snapshot(self) -> dict[str, Any]:
        return {
            "interaction_id": self.interaction_id,
            "generation_id": self.generation_id,
            "conversation_id": self.conversation_id,
            "timestamps": dict(self.timestamps),
            "counters": dict(self.counters),
        }
