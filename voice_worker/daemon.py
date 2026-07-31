"""Always-on local voice daemon.

The daemon owns microphone capture and speaker playback.  It delegates heavy
model work to the Python 3.12 acoustic worker and delegates language generation
to the existing backend route so Stage 10-13 infrastructure remains the source
of truth.
"""

from __future__ import annotations

import asyncio
import json
import os
from collections import deque
from contextlib import asynccontextmanager
from time import monotonic, time
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from voice_worker.daemon_audio import AdaptiveEndpointDetector, PreRollBuffer, SoundDeviceCapture, SoundDevicePlayback
from voice_worker.daemon_clients import ChatStreamClient, HeavyWorkerClient, PhraseAssembler, audio_rms
from voice_worker.daemon_contracts import (
    AudioFrame,
    ControlCommand,
    DaemonEvent,
    DaemonState,
    InteractionTimeline,
    QueueOverflowPolicy,
    SpeakRequest,
)
from voice_worker.daemon_queue import BoundedStageQueue
from voice_worker.daemon_state import (
    DaemonStateMachine,
    DeterministicControlClassifier,
    InvalidDaemonTransition,
    StaleDaemonEvent,
)


class ControlRequest(BaseModel):
    command: ControlCommand
    value: str | int | float | bool | None = None


class SpeakBody(BaseModel):
    text: str = Field(min_length=1, max_length=4_000)
    voice: str | None = None
    speed: float = Field(default=1.0, ge=0.75, le=1.5)
    interaction_id: str | None = None
    generation_id: str | None = None
    final: bool = False


class DiagnosticTurnBody(BaseModel):
    text: str = Field(min_length=1, max_length=2_000)
    acknowledge: bool = False


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().casefold() in {"1", "true", "yes", "on"}


class AlwaysOnVoiceDaemon:
    def __init__(self) -> None:
        self.sample_rate = _env_int("VOICE_DAEMON_SAMPLE_RATE", 16_000)
        self.frame_ms = _env_int("VOICE_DAEMON_FRAME_MS", 32)
        self.conversation_timeout_seconds = _env_int("VOICE_CONVERSATION_TIMEOUT_SECONDS", 30)
        self.personality = os.getenv("VOICE_PERSONALITY", "Jarvis")
        self.voice = os.getenv("VOICE_TTS_VOICE", "af_heart")
        self.wake_phrase = os.getenv("VOICE_WAKEWORD_PHRASE", "Hey LiveKit")
        self.duplex_mode = "HALF_DUPLEX"
        self.state = DaemonStateMachine()
        self.capture = SoundDeviceCapture(sample_rate=self.sample_rate, frame_ms=self.frame_ms)
        self.playback = SoundDevicePlayback()
        self.acoustic = HeavyWorkerClient(os.getenv("VOICE_WORKER_URL", "http://127.0.0.1:8014"))
        self.chat = ChatStreamClient(os.getenv("OMAI_BACKEND_URL", "http://127.0.0.1:8000"))
        self.frame_queue: BoundedStageQueue[AudioFrame] = BoundedStageQueue(
            "audio_frames", _env_int("VOICE_DAEMON_AUDIO_QUEUE", 160), QueueOverflowPolicy.DROP_OLDEST
        )
        self.speech_queue: BoundedStageQueue[SpeakRequest] = BoundedStageQueue(
            "speech", _env_int("VOICE_DAEMON_SPEECH_QUEUE", 8), QueueOverflowPolicy.REJECT_NEW
        )
        self.preroll = PreRollBuffer(self.sample_rate, _env_int("VOICE_DAEMON_PREROLL_MS", 800))
        self.endpoint = AdaptiveEndpointDetector(
            frame_ms=self.frame_ms,
            silence_ms=_env_int("VOICE_DAEMON_SILENCE_MS", 576),
            min_rms=_env_float("VOICE_DAEMON_MIN_RMS", 0.004),
            max_utterance_seconds=_env_float("VOICE_DAEMON_MAX_UTTERANCE_SECONDS", 30),
        )
        self.classifier = DeterministicControlClassifier()
        self.events: deque[dict[str, Any]] = deque(maxlen=200)
        self.event_subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self.timelines: deque[InteractionTimeline] = deque(maxlen=25)
        self.current_timeline: InteractionTimeline | None = None
        self.audio_task: asyncio.Task[None] | None = None
        self.speech_task: asyncio.Task[None] | None = None
        self.timeout_task: asyncio.Task[None] | None = None
        self.chat_task: asyncio.Task[None] | None = None
        self.turn_task: asyncio.Task[None] | None = None
        self.vad_task: asyncio.Task[None] | None = None
        self.wake_task: asyncio.Task[None] | None = None
        self.partial_task: asyncio.Task[None] | None = None
        self.warmup_task: asyncio.Task[None] | None = None
        self.enabled = False
        self.closing = False
        self.generation_epoch = 0
        self.conversation_id = f"voice-{uuid4()}"
        self.interaction_id: str | None = None
        self.generation_id: str | None = None
        self.partial_transcript = ""
        self.final_transcript = ""
        self.route = "Not selected"
        self.model = "Not selected"
        self.last_error = ""
        self.last_response = ""
        self.last_spoken_response = ""
        self.worker_health: dict[str, Any] = {}
        self._utterance_frames: list[bytes] = []
        self._live_vad_frames: deque[bytes] = deque(maxlen=max(1, round(1_500 / self.frame_ms)))
        self._silero_speaking = False
        self._silero_quiet_checks = 0
        self._live_vad_at = 0.0
        self._partial_requests = 0
        self._max_partial_requests = _env_int("VOICE_DAEMON_MAX_PARTIAL_REQUESTS", 8)
        self._partial_window_bytes = self.sample_rate * 2 * _env_int("VOICE_DAEMON_PARTIAL_WINDOW_SECONDS", 8)
        self._max_utterance_bytes = (
            self.sample_rate * 2 * _env_int("VOICE_DAEMON_MAX_UTTERANCE_SECONDS", 30)
        )
        self._wake_frames: deque[bytes] = deque(maxlen=max(1, round(3_500 / self.frame_ms)))
        self._wake_check_at = 0.0
        self._partial_check_at = 0.0
        self._wake_cooldown_until = 0.0
        self._last_active_at = monotonic()
        self._audio_recovery_at = 0.0

    async def start(self) -> None:
        if self.audio_task is not None:
            return
        self.audio_task = asyncio.create_task(self._audio_loop(), name="omai-daemon-audio")
        self.speech_task = asyncio.create_task(self._speech_loop(), name="omai-daemon-speech")
        self.warmup_task = asyncio.create_task(self._warmup_acoustic(), name="omai-daemon-warmup")
        await self.enable()

    async def close(self) -> None:
        self.closing = True
        await self._transition(DaemonState.SHUTTING_DOWN)
        tasks = tuple(
            task
            for task in (
            self.wake_task,
            self.vad_task,
            self.partial_task,
            self.chat_task,
            self.turn_task,
            self.timeout_task,
            self.audio_task,
            self.speech_task,
            self.warmup_task,
            )
            if task is not None and task is not asyncio.current_task()
        )
        for task in tasks:
            task.cancel()
        await self.chat.cancel()
        await self.acoustic.cancel()
        await self.capture.stop()
        await self.playback.close()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self.frame_queue.close()
        self.speech_queue.close()
        await self.acoustic.close()
        await self.chat.close()

    async def enable(self) -> None:
        self.enabled = True
        try:
            await self.capture.start(lambda frame: self.frame_queue.put_nowait(frame))
            await self.playback.start()
            await self._transition(DaemonState.ALWAYS_ON_WAKE_MODE)
            await self._emit("daemon_ready", {"message": "microphone owned by daemon"})
        except (OSError, RuntimeError) as exc:
            detail = str(exc)
            if isinstance(exc, PermissionError):
                detail = "microphone permission denied; enable Windows desktop-app microphone access"
            self.last_error = detail
            await self._transition(DaemonState.DEGRADED, error=detail)
            await self._emit("recoverable_error", {"component": "audio_device", "error": detail})

    async def disable(self) -> None:
        self.enabled = False
        await self.capture.stop()
        self.playback.stop()
        await self._transition(DaemonState.DISABLED)

    async def _transition(self, target: DaemonState, **payload: Any) -> None:
        previous = self.state.state
        try:
            self.state.transition(target, interaction_id=self.interaction_id, generation_id=self.generation_id)
        except (InvalidDaemonTransition, StaleDaemonEvent) as exc:
            self.last_error = str(exc)
            await self._emit(
                "recoverable_error",
                {"component": "state_machine", "error": str(exc), "requested_state": target.value},
            )
            return
        await self._emit("state_changed", {"from": previous.value, "state": target.value, **payload})

    async def _emit(self, event_type: str, payload: dict[str, Any] | None = None) -> None:
        event = DaemonEvent(
            type=event_type,
            state=self.state.state,
            payload=payload or {},
            interaction_id=self.interaction_id,
            generation_id=self.generation_id,
        ).as_dict()
        event["timestamp"] = time()
        self.events.append(event)
        stale: list[asyncio.Queue[dict[str, Any]]] = []
        for subscriber in self.event_subscribers:
            try:
                subscriber.put_nowait(event)
            except asyncio.QueueFull:
                stale.append(subscriber)
        for subscriber in stale:
            self.event_subscribers.discard(subscriber)

    async def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=50)
        self.event_subscribers.add(queue)
        await queue.put({"type": "snapshot", "state": self.state.state.value, "payload": self.status()})
        return queue

    def unsubscribe(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        self.event_subscribers.discard(queue)

    async def control(self, request: ControlRequest) -> dict[str, Any]:
        command, value = request.command, request.value
        if command == ControlCommand.ENABLE:
            await self.enable()
        elif command == ControlCommand.DISABLE:
            await self.disable()
        elif command == ControlCommand.WAKE:
            await self._activate_conversation(ack=True)
        elif command == ControlCommand.SLEEP:
            await self._sleep()
        elif command == ControlCommand.STOP_SPEAKING:
            await self._stop_speaking()
        elif command == ControlCommand.PAUSE:
            self.playback.pause()
            await self._emit("playback_paused")
        elif command == ControlCommand.CONTINUE:
            self.playback.resume()
            await self._emit("playback_resumed")
        elif command == ControlCommand.REPLAY:
            if self.last_spoken_response:
                await self.enqueue_speech(self.last_spoken_response, final=True)
                await self._emit("replay_started", {"characters": len(self.last_spoken_response)})
            else:
                await self._emit("recoverable_error", {"component": "replay", "error": "nothing to replay"})
        elif command == ControlCommand.STAY_AWAKE:
            self._last_active_at = monotonic()
            await self._transition(DaemonState.LISTENING)
        elif command == ControlCommand.SET_PERSONALITY and isinstance(value, str):
            self.personality = value
            await self._emit("configuration_changed", {"personality": value})
        elif command == ControlCommand.SET_CONVERSATION_TIMEOUT and isinstance(value, int | float):
            self.conversation_timeout_seconds = min(120, max(15, int(value)))
            await self._emit(
                "configuration_changed",
                {"conversation_timeout_seconds": self.conversation_timeout_seconds},
            )
        elif command == ControlCommand.SET_INPUT_DEVICE:
            try:
                await self.capture.select_device(None if value in {"", None} else value)
                await self._emit("device_changed", {"kind": "input", "device": self.capture.device_name})
            except (OSError, RuntimeError, ValueError) as exc:
                self.last_error = f"input device unavailable: {exc}"
                await self._emit("recoverable_error", {"component": "input_device", "error": self.last_error})
        elif command == ControlCommand.SET_OUTPUT_DEVICE:
            try:
                await self.playback.select_device(None if value in {"", None} else value)
                await self._emit("device_changed", {"kind": "output", "device": self.playback.device_name})
            except (OSError, RuntimeError, ValueError) as exc:
                self.last_error = f"output device unavailable: {exc}"
                await self._emit("recoverable_error", {"component": "output_device", "error": self.last_error})
        elif command == ControlCommand.TEST_SPEAKER:
            await self.enqueue_speech("OMAI local voice playback is ready.", final=True)
        elif command == ControlCommand.TEST_MICROPHONE:
            await self._emit("microphone_test", {"running": self.capture.running, "device": self.capture.device_name})
        elif command == ControlCommand.OPEN_DASHBOARD:
            await self._emit("open_dashboard_requested")
        elif command == ControlCommand.QUIT:
            await self.close()
        return self.status()

    async def _activate_conversation(self, *, ack: bool) -> None:
        self.interaction_id = f"int-{uuid4()}"
        self.generation_id = f"gen-{uuid4()}"
        self.state.bind(self.interaction_id, self.generation_id)
        self.current_timeline = InteractionTimeline(self.interaction_id, self.generation_id, self.conversation_id)
        self.current_timeline.mark("wake_detected_at")
        self.timelines.append(self.current_timeline)
        self._last_active_at = monotonic()
        await self._transition(DaemonState.WAKE_DETECTED)
        if ack and _env_bool("VOICE_DAEMON_SPOKEN_WAKE_ACK", False):
            await self.enqueue_speech("Yes?", interaction_id=self.interaction_id, generation_id=self.generation_id)
        await self._transition(DaemonState.ACTIVE_CONVERSATION)
        await self._transition(DaemonState.LISTENING)

    def _begin_turn_timeline(self) -> None:
        if self.interaction_id is None:
            self.interaction_id = f"int-{uuid4()}"
        self.generation_id = f"gen-{uuid4()}"
        self.state.bind(self.interaction_id, self.generation_id)
        self.current_timeline = InteractionTimeline(self.interaction_id, self.generation_id, self.conversation_id)
        self.timelines.append(self.current_timeline)

    async def _warmup_acoustic(self) -> None:
        await self._emit("warmup_started")
        try:
            async with asyncio.timeout(_env_float("VOICE_DAEMON_WARMUP_TIMEOUT_SECONDS", 90.0)):
                result = await self.acoustic.warmup()
                self.worker_health = await self.acoustic.health()
            await self._emit("warmup_completed", result)
            await self._emit("worker_health_changed", dict(self.worker_health))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.last_error = f"warmup failed: {exc}"
            await self._emit("warmup_failed", {"error": str(exc)})

    async def _sleep(self) -> None:
        self._clear_turn()
        await self._transition(DaemonState.SLEEPING)

    async def _stop_speaking(self) -> None:
        active_turn = self.state.state in {
            DaemonState.TRANSCRIBING,
            DaemonState.ROUTING,
            DaemonState.GENERATING,
            DaemonState.SPEAKING,
        }
        self.generation_epoch += 1
        old_generation = self.generation_id
        for task in (self.turn_task, self.chat_task, self.partial_task):
            if task is not None and task is not asyncio.current_task() and not task.done():
                task.cancel()
        await self.chat.cancel()
        self.playback.stop()
        await self.acoustic.cancel()
        self.speech_queue.discard(
            lambda item: old_generation is None or item.generation_id == old_generation
        )
        self.partial_transcript = ""
        if active_turn:
            await self._transition(DaemonState.INTERRUPTED)
        await self._emit("interrupted", {"generation_id": old_generation})
        if not self.enabled:
            target = DaemonState.SLEEPING
        elif active_turn:
            target = DaemonState.LISTENING
        elif self.state.state == DaemonState.SLEEPING:
            target = DaemonState.SLEEPING
        else:
            target = DaemonState.ALWAYS_ON_WAKE_MODE
        if target != self.state.state:
            await self._transition(target)

    def _clear_turn(self) -> None:
        self.partial_transcript = ""
        self.final_transcript = ""
        self._utterance_frames.clear()
        self._live_vad_frames.clear()
        self._silero_speaking = False
        self._silero_quiet_checks = 0
        self._partial_requests = 0
        self.endpoint.reset()

    async def _audio_loop(self) -> None:
        while not self.closing:
            try:
                frame = await self.frame_queue.get(timeout=0.5)
            except TimeoutError:
                await self._maybe_recover_capture()
                await self._maybe_conversation_timeout()
                continue
            self.preroll.append(frame)
            state = self.state.state
            if state in {DaemonState.ALWAYS_ON_WAKE_MODE, DaemonState.SLEEPING}:
                await self._process_wake_frame(frame)
            elif state in {DaemonState.LISTENING, DaemonState.ACTIVE_CONVERSATION}:
                await self._process_conversation_frame(frame)
            elif state == DaemonState.SPEAKING:
                # Safe Windows fallback: never feed local speaker output back into
                # endpointing. Manual stop remains available and listening resumes
                # immediately when playback is cancelled or completes.
                continue
            await self._maybe_conversation_timeout()

    async def _maybe_recover_capture(self) -> None:
        if not self.enabled or self.closing or monotonic() < self._audio_recovery_at:
            return
        last_frame_at = getattr(self.capture, "last_frame_at", monotonic())
        stalled = self.capture.running and monotonic() - last_frame_at > 3.0
        if self.capture.running and not stalled:
            return
        self._audio_recovery_at = monotonic() + 2.0
        await self._transition(DaemonState.RECOVERING)
        try:
            await self.capture.stop()
            await self.capture.start(lambda frame: self.frame_queue.put_nowait(frame))
            self.last_error = ""
            await self._emit("device_changed", {"kind": "input", "device": self.capture.device_name})
            await self._transition(
                DaemonState.LISTENING
                if self.interaction_id is not None
                else DaemonState.ALWAYS_ON_WAKE_MODE
            )
        except (OSError, RuntimeError) as exc:
            self.last_error = f"microphone recovery failed: {exc}"
            await self._emit("recoverable_error", {"component": "input_device", "error": self.last_error})

    async def _process_wake_frame(self, frame: AudioFrame) -> None:
        self._wake_frames.append(frame.pcm16)
        now = monotonic()
        if now < self._wake_cooldown_until or now < self._wake_check_at:
            return
        self._wake_check_at = now + 0.45
        audio = b"".join(self._wake_frames)
        if len(audio) < self.sample_rate * 2 or audio_rms(audio) < 0.002:
            return
        if self.wake_task is None or self.wake_task.done():
            self.wake_task = asyncio.create_task(self._check_wake(audio), name="omai-daemon-wake")

    async def _check_wake(self, audio: bytes) -> None:
        started_ms = monotonic() * 1_000
        try:
            result = await self.acoustic.wake(audio)
            await self._emit("wake_evaluated", {"detected": result.get("detected"), "score": result.get("score")})
            if result.get("detected"):
                self._wake_cooldown_until = monotonic() + 2.0
                await self._activate_conversation(ack=True)
                if self.current_timeline is not None:
                    self.current_timeline.mark("wake_check_started_at", started_ms)
                await self._emit("wake_detected", {"phrase": self.wake_phrase, "score": result.get("score")})
        except (OSError, RuntimeError) as exc:
            self.last_error = str(exc)
            await self._transition(DaemonState.RECOVERING, error=str(exc))

    async def _process_conversation_frame(self, frame: AudioFrame) -> None:
        self._live_vad_frames.append(frame.pcm16)
        if self._silero_speaking:
            self._utterance_frames.append(frame.pcm16)
            await self._maybe_partial_transcript()
            if sum(map(len, self._utterance_frames)) >= self._max_utterance_bytes:
                await self._finalize_utterance("max_duration")
                return
        now = monotonic()
        if (
            now >= self._live_vad_at
            and len(self._live_vad_frames) * self.frame_ms >= 640
            and (self.vad_task is None or self.vad_task.done())
        ):
            self._live_vad_at = now + 0.25
            audio = b"".join(self._live_vad_frames)
            self.vad_task = asyncio.create_task(self._check_live_vad(audio), name="omai-daemon-live-vad")

    async def _check_live_vad(self, audio: bytes) -> None:
        try:
            result = await self.acoustic.vad(audio)
            speech = bool(result.get("speech"))
            if speech:
                self._silero_quiet_checks = 0
                if not self._silero_speaking:
                    self._silero_speaking = True
                    self._utterance_frames = self.preroll.snapshot()
                    await self._emit("speech_started", {"detector": "silero"})
                    await self._emit("vad_speech_start", {"detector": "silero"})
            elif self._silero_speaking:
                self._silero_quiet_checks += 1
                if self._silero_quiet_checks == 1 and self.current_timeline is not None:
                    self.current_timeline.mark("speech_ended_at")
                if self._silero_quiet_checks >= 2:
                    self._silero_speaking = False
                    await self._emit("speech_ended", {"detector": "silero"})
                    await self._finalize_utterance("silero_speech_end")
        except asyncio.CancelledError:
            raise
        except (OSError, RuntimeError) as exc:
            self.last_error = f"live VAD unavailable: {exc}"
            await self._emit("recoverable_error", {"component": "vad", "error": self.last_error})

    async def _maybe_partial_transcript(self) -> None:
        now = monotonic()
        if (
            now < self._partial_check_at
            or not self._utterance_frames
            or self._partial_requests >= self._max_partial_requests
        ):
            return
        audio = b"".join(self._utterance_frames)
        if len(audio) < self.sample_rate * 2 * 2:
            return
        self._partial_check_at = now + 1.5
        if self.partial_task is None or self.partial_task.done():
            self._partial_requests += 1
            self.partial_task = asyncio.create_task(
                self._partial_transcribe(audio[-self._partial_window_bytes :]),
                name="omai-daemon-partial-stt",
            )

    async def _partial_transcribe(self, audio: bytes) -> None:
        try:
            result = await self.acoustic.transcribe(audio, language="auto", partial=True)
            transcript = str(result.get("transcript", "")).strip()
            if transcript and transcript != self.partial_transcript:
                self.partial_transcript = transcript
                if (
                    self.current_timeline is not None
                    and "first_partial_transcript_at" not in self.current_timeline.timestamps
                ):
                    self.current_timeline.mark("first_partial_transcript_at")
                await self._emit("partial_transcript", {"text": transcript, "language": result.get("language")})
        except (OSError, RuntimeError) as exc:
            await self._emit("recoverable_error", {"component": "partial_stt", "error": str(exc)})

    async def _finalize_utterance(self, reason: str) -> None:
        audio = b"".join(self._utterance_frames)
        self._utterance_frames = []
        self._live_vad_frames.clear()
        self._silero_speaking = False
        self._silero_quiet_checks = 0
        if audio_rms(audio) < 0.002 or len(audio) < self.sample_rate:
            await self._emit("utterance_rejected", {"reason": "no_speech", "rms": audio_rms(audio)})
            await self._transition(DaemonState.LISTENING)
            return
        self._begin_turn_timeline()
        if self.current_timeline is not None:
            if "speech_ended_at" not in self.current_timeline.timestamps:
                self.current_timeline.mark("speech_ended_at")
            self.current_timeline.mark("endpoint_finalized_at")
        await self._emit("utterance_finalized", {"reason": reason, "bytes": len(audio)})
        if self.turn_task is not None and not self.turn_task.done():
            await self._emit("recoverable_error", {"component": "turn", "error": "previous turn still active"})
            return
        self.turn_task = asyncio.create_task(self._transcribe_and_route(audio), name="omai-daemon-turn")

    async def _transcribe_and_route(self, audio: bytes) -> None:
        started = monotonic()
        await self._transition(DaemonState.TRANSCRIBING)
        try:
            result = await self.acoustic.transcribe(audio, language="auto", partial=False)
            transcript = str(result.get("transcript", "")).strip()
            if not transcript:
                raise RuntimeError("empty transcription")
            self.final_transcript = transcript
            self.partial_transcript = ""
            if self.current_timeline is not None:
                self.current_timeline.mark("final_transcript_at")
                self.current_timeline.counters["stt_ms"] = (monotonic() - started) * 1_000
            await self._emit("final_transcript", {"text": transcript, "language": result.get("language")})
        except (OSError, RuntimeError) as exc:
            self.last_error = str(exc)
            await self._transition(DaemonState.RECOVERING, error=str(exc))
            await self._transition(DaemonState.LISTENING)
            return

        control = self.classifier.classify(self.final_transcript)
        if control is not None:
            await self.control(ControlRequest(command=control.command, value=control.value))
            return
        await self._route_to_chat(self.final_transcript)

    async def _route_to_chat(self, transcript: str) -> None:
        generation_id = self.generation_id
        interaction_id = self.interaction_id
        generation_epoch = self.generation_epoch
        self.chat_task = asyncio.current_task()
        self._last_active_at = monotonic()
        request_id = f"voice-daemon-{uuid4()}"
        await self._emit("request_started", {"request_id": request_id})
        await self._emit("thinking", {"request_id": request_id})
        await self._transition(DaemonState.ROUTING)
        self.route = "voice-fast"
        self.model = os.getenv("VOICE_FAST_MODEL", "qwen2.5:3b-instruct")
        if self.current_timeline is not None:
            self.current_timeline.mark("route_selected_at")
            self.current_timeline.counters.update({"route": self.route, "model": self.model})
        await self._transition(DaemonState.GENERATING)
        assembler = PhraseAssembler()
        answer = ""
        first_token = False
        sequence = 0
        try:
            stream = self.chat.stream(
                request_id=request_id,
                conversation_id=self.conversation_id,
                messages=[{"role": "user", "content": transcript}],
                personality=self.personality,
            )
            async for event in stream:
                if (
                    generation_epoch != self.generation_epoch
                    or generation_id != self.generation_id
                    or interaction_id != self.interaction_id
                ):
                    raise asyncio.CancelledError
                text = str(event.get("text") or event.get("delta") or "")
                if text and not first_token:
                    first_token = True
                    if self.current_timeline is not None:
                        self.current_timeline.mark("first_token_at")
                    await self._emit("first_token", {"request_id": request_id})
                if not text:
                    continue
                answer += text
                await self._emit("display_chunk", {"text": text})
                await self._emit("token_batch", {"characters": len(text)})
                for phrase in assembler.feed(text):
                    sequence += 1
                    if (
                        self.current_timeline is not None
                        and "first_phrase_ready_at" not in self.current_timeline.timestamps
                    ):
                        self.current_timeline.mark("first_phrase_ready_at")
                    await self._emit("phrase_ready", {"sequence": sequence, "characters": len(phrase)})
                    await self.enqueue_speech(
                        phrase,
                        sequence=sequence,
                        interaction_id=interaction_id,
                        generation_id=generation_id,
                    )
            for phrase in assembler.finish():
                sequence += 1
                await self.enqueue_speech(
                    phrase,
                    sequence=sequence,
                    interaction_id=interaction_id,
                    generation_id=generation_id,
                    final=True,
                )
            self.last_response = answer
            self.last_spoken_response = PhraseAssembler.speech_safe(answer)
            if self.current_timeline is not None:
                self.current_timeline.mark("llm_completed_at")
            await self._emit("assistant_final", {"text": answer, "characters": len(answer)})
            await self._emit("response_completed", {"characters": len(answer)})
        except asyncio.CancelledError:
            await self._emit("response_cancelled", {"request_id": request_id})
            raise
        except Exception as exc:
            self.last_error = str(exc)
            await self._emit("response_failed", {"error": str(exc)})
            await self._transition(DaemonState.RECOVERING, error=str(exc))
        finally:
            self._last_active_at = monotonic()
            if self.chat_task is asyncio.current_task():
                self.chat_task = None
            if self.enabled and self.state.state == DaemonState.RECOVERING:
                await self._transition(DaemonState.LISTENING)

    async def enqueue_speech(
        self,
        text: str,
        *,
        sequence: int = 0,
        interaction_id: str | None = None,
        generation_id: str | None = None,
        final: bool = False,
    ) -> bool:
        resolved_interaction = interaction_id or self.interaction_id or f"int-{uuid4()}"
        resolved_generation = generation_id or self.generation_id or f"gen-{uuid4()}"
        if (
            self.interaction_id is not None
            and self.generation_id is not None
            and (
                resolved_interaction != self.interaction_id
                or resolved_generation != self.generation_id
            )
        ):
            await self._emit(
                "stale_tts_rejected",
                {"sequence": sequence, "generation_id": resolved_generation},
            )
            return False
        request = SpeakRequest(
            interaction_id=resolved_interaction,
            generation_id=resolved_generation,
            sequence=sequence,
            text=text,
            voice=self.voice,
            speed=1.0,
            final=final,
        )
        accepted = await self.speech_queue.put(request, timeout=0.25)
        await self._emit(
            "tts_queued" if accepted else "queue_overflow",
            {"sequence": sequence, "characters": len(text)},
        )
        return accepted

    async def _speech_loop(self) -> None:
        while not self.closing:
            try:
                request = await self.speech_queue.get(timeout=0.5)
            except TimeoutError:
                continue
            epoch = self.generation_epoch
            if (
                request.interaction_id != self.interaction_id
                or request.generation_id != self.generation_id
            ):
                await self._emit("stale_tts_rejected", {"sequence": request.sequence})
                continue
            try:
                await self._transition(DaemonState.SPEAKING)
                await self._emit("tts_started", {"sequence": request.sequence, "characters": len(request.text)})
                wav = await self.acoustic.synthesize(request.text, voice=request.voice, speed=request.speed)
                if (
                    epoch != self.generation_epoch
                    or request.generation_id != self.generation_id
                ):
                    await self._emit("stale_tts_rejected", {"sequence": request.sequence})
                    continue
                is_current_turn = (
                    self.current_timeline is not None
                    and self.current_timeline.generation_id == request.generation_id
                    and self.generation_id == request.generation_id
                )
                if is_current_turn and "first_tts_audio_at" not in self.current_timeline.timestamps:
                    self.current_timeline.mark("first_tts_audio_at")
                await self._emit("tts_audio_ready", {"sequence": request.sequence, "bytes": len(wav)})
                await self._emit("tts_chunk_ready", {"sequence": request.sequence, "bytes": len(wav)})
                await self._emit("playback_started", {"sequence": request.sequence})
                if is_current_turn and "playback_started_at" not in self.current_timeline.timestamps:
                    self.current_timeline.mark("playback_started_at")
                await self.playback.play(wav, epoch)
                await self._emit("playback_completed", {"sequence": request.sequence})
                if is_current_turn:
                    self._last_active_at = monotonic()
                    self.current_timeline.mark("playback_completed_at")
            except asyncio.CancelledError:
                await self._emit("playback_cancelled", {"sequence": request.sequence})
            except Exception as exc:
                self.last_error = str(exc)
                await self._transition(DaemonState.RECOVERING, error=str(exc))
                try:
                    await self.playback.close()
                    await self.playback.start()
                    await self._emit("device_changed", {"kind": "output", "device": self.playback.device_name})
                    await self._transition(DaemonState.LISTENING)
                except (OSError, RuntimeError) as recovery_exc:
                    self.last_error = f"speaker recovery failed: {recovery_exc}"
                    await self._emit(
                        "recoverable_error",
                        {"component": "output_device", "error": self.last_error},
                    )
            finally:
                if (
                    self.enabled
                    and self.speech_queue.depth == 0
                    and self.state.state == DaemonState.SPEAKING
                    and request.generation_id == self.generation_id
                ):
                    await self._transition(DaemonState.LISTENING)

    async def _maybe_conversation_timeout(self) -> None:
        if self.state.state not in {DaemonState.LISTENING, DaemonState.ACTIVE_CONVERSATION}:
            return
        if monotonic() - self._last_active_at >= self.conversation_timeout_seconds:
            await self._transition(DaemonState.ALWAYS_ON_WAKE_MODE)

    def _queue_snapshots(self) -> list[dict[str, Any]]:
        return [self.frame_queue.snapshot(), self.speech_queue.snapshot()]

    def devices(self) -> dict[str, Any]:
        try:
            capture_devices = [
                {
                    "id": item["id"],
                    "label": item["name"],
                    "is_default": item["id"] == getattr(self.capture, "device_id", None),
                }
                for item in self.capture.devices()
                if item["input_channels"] > 0
            ]
            playback_devices = [
                {
                    "id": item["id"],
                    "label": item["name"],
                    "is_default": item["id"] == getattr(self.playback, "device_id", None),
                }
                for item in self.playback.devices()
            ]
        except (OSError, RuntimeError) as exc:
            self.last_error = str(exc)
            capture_devices = []
            playback_devices = []
        return {
            "state": self.state.state.value,
            "input_devices": capture_devices,
            "output_devices": playback_devices,
            "selected_input_device": getattr(
                self.capture, "device_id", self.capture.device_name or ""
            ),
            "selected_output_device": getattr(
                self.playback, "device_id", self.playback.device_name or ""
            ),
        }

    def status(self) -> dict[str, Any]:
        timeline = self.current_timeline.safe_snapshot() if self.current_timeline is not None else {}
        latency = self._latency_from_timeline(timeline)
        remaining = None
        if self.state.state in {DaemonState.LISTENING, DaemonState.ACTIVE_CONVERSATION}:
            remaining = max(0.0, self.conversation_timeout_seconds - (monotonic() - self._last_active_at))
        return {
            "daemon": "READY" if self.state.state not in {DaemonState.ERROR, DaemonState.DEGRADED} else "DEGRADED",
            "state": self.state.state.value,
            "wake_listening": self.state.state == DaemonState.ALWAYS_ON_WAKE_MODE,
            "wake_phrase": self.wake_phrase,
            "conversation_active": self.state.state in {DaemonState.ACTIVE_CONVERSATION, DaemonState.LISTENING},
            "partial_transcript": self.partial_transcript,
            "final_transcript": self.final_transcript,
            "assistant_response": self.last_response,
            "route": self.route,
            "model": self.model,
            "conversation_timeout_seconds": self.conversation_timeout_seconds,
            "conversation_remaining_seconds": remaining,
            "personality": self.personality,
            "queues": self._queue_snapshots(),
            "latency": latency,
            "microphone_owned": self.capture.running,
            "duplex_mode": self.duplex_mode,
            "listening": self.state.state in {
                DaemonState.ALWAYS_ON_WAKE_MODE,
                DaemonState.LISTENING,
                DaemonState.ACTIVE_CONVERSATION,
            },
            "speaking": self.state.state == DaemonState.SPEAKING,
            "worker_health": dict(self.worker_health),
            "sample_rate": self.sample_rate,
            "selected_input_device": getattr(
                self.capture, "device_id", self.capture.device_name or ""
            ),
            "selected_output_device": getattr(
                self.playback, "device_id", self.playback.device_name or ""
            ),
            "recovery": "IDLE" if not self.last_error else "LAST_ERROR",
            "last_error": self.last_error,
            "interaction_id": self.interaction_id,
            "events": list(self.events)[-20:],
            "timeline": timeline,
            "updated_at": time(),
        }

    @staticmethod
    def _latency_from_timeline(timeline: dict[str, Any]) -> dict[str, float | None]:
        stamps = timeline.get("timestamps", {}) if timeline else {}

        def delta(end: str, start: str) -> float | None:
            if end in stamps and start in stamps:
                return max(0.0, float(stamps[end]) - float(stamps[start]))
            return None

        return {
            "wake_ms": delta("wake_detected_at", "wake_check_started_at"),
            "endpoint_ms": delta("endpoint_finalized_at", "speech_ended_at"),
            "stt_ms": delta("final_transcript_at", "endpoint_finalized_at"),
            "first_token_ms": delta("first_token_at", "route_selected_at"),
            "first_audio_ms": delta("first_tts_audio_at", "route_selected_at"),
            "total_ms": delta("playback_completed_at", "speech_ended_at"),
        }


daemon = AlwaysOnVoiceDaemon()


@asynccontextmanager
async def lifespan(_: FastAPI):
    await daemon.start()
    try:
        yield
    finally:
        await daemon.close()


app = FastAPI(title="OMAI Always-On Voice Daemon", lifespan=lifespan)


@app.get("/health/status")
async def health_status() -> dict[str, Any]:
    return daemon.status()


@app.get("/status")
async def status() -> dict[str, Any]:
    return daemon.status()


@app.get("/devices")
async def devices() -> dict[str, Any]:
    return daemon.devices()


@app.get("/diagnostics")
async def diagnostics() -> dict[str, Any]:
    return daemon.status()


@app.post("/diagnostics/text-turn")
async def diagnostic_text_turn(request: DiagnosticTurnBody) -> dict[str, Any]:
    if daemon.state.state in {
        DaemonState.TRANSCRIBING,
        DaemonState.ROUTING,
        DaemonState.GENERATING,
        DaemonState.SPEAKING,
    }:
        raise HTTPException(status_code=409, detail=f"daemon is busy: {daemon.state.state.value}")
    if daemon.state.state not in {DaemonState.LISTENING, DaemonState.ACTIVE_CONVERSATION}:
        await daemon._activate_conversation(ack=request.acknowledge)
    daemon._begin_turn_timeline()
    daemon.final_transcript = request.text
    if daemon.current_timeline is not None:
        now = monotonic() * 1_000
        daemon.current_timeline.mark("speech_ended_at", now)
        daemon.current_timeline.mark("endpoint_finalized_at", now)
        daemon.current_timeline.mark("final_transcript_at", now)
    await daemon._emit("final_transcript", {"text": request.text, "diagnostic": True})
    await daemon._route_to_chat(request.text)
    return daemon.status()


@app.post("/control")
async def control(request: ControlRequest) -> dict[str, Any]:
    return await daemon.control(request)


@app.post("/speak")
async def speak(request: SpeakBody) -> dict[str, Any]:
    await daemon.enqueue_speech(
        request.text,
        interaction_id=request.interaction_id,
        generation_id=request.generation_id,
        final=request.final,
    )
    return daemon.status()


@app.get("/events")
async def events() -> StreamingResponse:
    queue = await daemon.subscribe()

    async def stream():
        try:
            while True:
                event = await queue.get()
                name = str(event.get("type", "message"))
                yield f"event: {name}\ndata: {json.dumps(event)}\n\n".encode()
        finally:
            daemon.unsubscribe(queue)

    return StreamingResponse(stream(), media_type="text/event-stream")
