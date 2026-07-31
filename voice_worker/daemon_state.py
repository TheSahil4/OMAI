"""Validated daemon state and deterministic local voice controls."""

from __future__ import annotations

import re
from dataclasses import dataclass
from time import monotonic

from voice_worker.daemon_contracts import ControlCommand, DaemonState


class InvalidDaemonTransitionError(RuntimeError):
    """Raised when an event would move the daemon through an invalid edge."""


class StaleDaemonEventError(RuntimeError):
    """Raised when an obsolete interaction tries to mutate current state."""


InvalidDaemonTransition = InvalidDaemonTransitionError
StaleDaemonEvent = StaleDaemonEventError


class DaemonStateMachine:
    _COMMON = {
        DaemonState.DEGRADED,
        DaemonState.RECOVERING,
        DaemonState.ERROR,
        DaemonState.SHUTTING_DOWN,
        DaemonState.DISABLED,
    }
    _TRANSITIONS: dict[DaemonState, set[DaemonState]] = {
        DaemonState.STARTING: {DaemonState.ALWAYS_ON_WAKE_MODE, DaemonState.DEGRADED},
        DaemonState.ALWAYS_ON_WAKE_MODE: {
            DaemonState.WAKE_DETECTED,
            DaemonState.LISTENING,
            DaemonState.SLEEPING,
        },
        DaemonState.WAKE_DETECTED: {DaemonState.ACTIVE_CONVERSATION, DaemonState.LISTENING},
        DaemonState.ACTIVE_CONVERSATION: {
            DaemonState.LISTENING,
            DaemonState.ROUTING,
            DaemonState.GENERATING,
            DaemonState.SPEAKING,
            DaemonState.ALWAYS_ON_WAKE_MODE,
            DaemonState.SLEEPING,
        },
        DaemonState.LISTENING: {
            DaemonState.TRANSCRIBING,
            DaemonState.ACTIVE_CONVERSATION,
            DaemonState.ALWAYS_ON_WAKE_MODE,
            DaemonState.SLEEPING,
        },
        DaemonState.TRANSCRIBING: {
            DaemonState.ROUTING,
            DaemonState.LISTENING,
            DaemonState.ACTIVE_CONVERSATION,
            DaemonState.INTERRUPTED,
        },
        DaemonState.ROUTING: {
            DaemonState.GENERATING,
            DaemonState.LISTENING,
            DaemonState.ACTIVE_CONVERSATION,
            DaemonState.INTERRUPTED,
        },
        DaemonState.GENERATING: {
            DaemonState.SPEAKING,
            DaemonState.INTERRUPTED,
            DaemonState.ACTIVE_CONVERSATION,
            DaemonState.LISTENING,
        },
        DaemonState.SPEAKING: {
            DaemonState.INTERRUPTED,
            DaemonState.ACTIVE_CONVERSATION,
            DaemonState.LISTENING,
        },
        DaemonState.INTERRUPTED: {
            DaemonState.LISTENING,
            DaemonState.ACTIVE_CONVERSATION,
            DaemonState.SPEAKING,
        },
        DaemonState.SLEEPING: {DaemonState.WAKE_DETECTED, DaemonState.ALWAYS_ON_WAKE_MODE},
        DaemonState.DISABLED: {DaemonState.STARTING, DaemonState.ALWAYS_ON_WAKE_MODE},
        DaemonState.DEGRADED: {
            DaemonState.RECOVERING,
            DaemonState.ALWAYS_ON_WAKE_MODE,
            DaemonState.SLEEPING,
        },
        DaemonState.RECOVERING: {
            DaemonState.ALWAYS_ON_WAKE_MODE,
            DaemonState.LISTENING,
            DaemonState.DEGRADED,
        },
        DaemonState.ERROR: {DaemonState.RECOVERING, DaemonState.DISABLED},
        DaemonState.SHUTTING_DOWN: set(),
    }

    def __init__(self) -> None:
        self.state = DaemonState.STARTING
        self.interaction_id: str | None = None
        self.generation_id: str | None = None
        self.changed_at = monotonic()

    def bind(self, interaction_id: str, generation_id: str) -> None:
        self.interaction_id = interaction_id
        self.generation_id = generation_id

    def accepts(self, interaction_id: str | None, generation_id: str | None) -> bool:
        if interaction_id is not None and self.interaction_id not in {None, interaction_id}:
            return False
        return generation_id is None or self.generation_id in {None, generation_id}

    def transition(
        self,
        target: DaemonState,
        *,
        interaction_id: str | None = None,
        generation_id: str | None = None,
    ) -> None:
        if not self.accepts(interaction_id, generation_id):
            raise StaleDaemonEventError(f"stale event for {interaction_id}/{generation_id}")
        if target == self.state:
            return
        allowed = self._TRANSITIONS[self.state] | self._COMMON
        if target not in allowed:
            raise InvalidDaemonTransitionError(f"{self.state.value} -> {target.value}")
        self.state = target
        self.changed_at = monotonic()


@dataclass(frozen=True, slots=True)
class ClassifiedControl:
    command: ControlCommand
    value: str | float | None = None


class DeterministicControlClassifier:
    """Classifies safety-critical controls without an LLM."""

    _SPACE = re.compile(r"[^\w\u0900-\u097f]+", re.UNICODE)
    _COMMANDS: tuple[tuple[ControlCommand, tuple[str, ...]], ...] = (
        (ControlCommand.STOP_SPEAKING, ("stop speaking", "be quiet", "chup ho jao", "bolna band karo")),
        (ControlCommand.SLEEP, ("stop listening", "go to sleep", "sleep mode", "sona mode")),
        (ControlCommand.WAKE, ("wake up omai", "hey omai", "wake omai")),
        (ControlCommand.PAUSE, ("pause", "wait", "ruko")),
        (ControlCommand.CONTINUE, ("continue", "resume", "carry on", "aage bolo", "next", "go on", "aage")),
        (ControlCommand.REPLAY, ("repeat", "replay", "last point repeat karo")),
        (ControlCommand.STAY_AWAKE, ("stay awake", "keep listening")),
        (ControlCommand.OPEN_DASHBOARD, ("open dashboard", "show dashboard")),
        (ControlCommand.DISABLE, ("disable voice", "turn off voice")),
    )

    @classmethod
    def normalize(cls, text: str) -> str:
        return " ".join(cls._SPACE.sub(" ", text.casefold()).split())

    def classify(self, text: str) -> ClassifiedControl | None:
        normalized = self.normalize(text)
        for command, phrases in self._COMMANDS:
            if normalized in phrases:
                return ClassifiedControl(command)
        slow = re.fullmatch(r"(?:speak )?(slow(?:ly)?|dheere(?: bolo)?)", normalized)
        if slow:
            return ClassifiedControl(ControlCommand.SET_PERSONALITY, "slow")
        fast = re.fullmatch(r"(?:speak )?(fast(?:er)?|jaldi(?: bolo)?)", normalized)
        if fast:
            return ClassifiedControl(ControlCommand.SET_PERSONALITY, "fast")
        return None
