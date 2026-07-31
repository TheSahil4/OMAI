import asyncio
from collections.abc import AsyncIterator
from typing import Any

import pytest

from voice_worker.daemon import AlwaysOnVoiceDaemon, ControlRequest
from voice_worker.daemon_audio import normalize_device_id
from voice_worker.daemon_contracts import AudioFrame, ControlCommand, DaemonState, QueueOverflowPolicy
from voice_worker.daemon_queue import BoundedStageQueue
from voice_worker.daemon_state import DaemonStateMachine, DeterministicControlClassifier, InvalidDaemonTransition


class FakeCapture:
    running = False
    device_name = "test microphone"

    async def start(self, consumer: Any) -> None:
        self.running = True
        self.consumer = consumer

    async def stop(self) -> None:
        self.running = False

    def devices(self) -> list[dict[str, Any]]:
        return [{"id": "mic", "name": "test microphone", "input_channels": 1, "output_channels": 0}]

    async def select_device(self, device: int | str | None) -> None:
        self.device_name = str(device or "test microphone")


class FakePlayback:
    running = False
    device_name = "test speaker"

    async def start(self) -> None:
        self.running = True

    async def play(self, wav: bytes, cancellation_epoch: int) -> None:
        self.last_audio = wav

    def stop(self) -> None:
        self.stopped = True

    def pause(self) -> None:
        self.paused = True

    def resume(self) -> None:
        self.paused = False

    async def close(self) -> None:
        self.running = False

    def devices(self) -> list[dict[str, Any]]:
        return [{"id": "speaker", "name": "test speaker", "output_channels": 1}]

    async def select_device(self, device: int | str | None) -> None:
        self.device_name = str(device or "test speaker")


class FakeAcoustic:
    async def health(self) -> dict[str, Any]:
        return {"worker": "READY"}

    async def wake(self, pcm16: bytes) -> dict[str, Any]:
        return {"detected": True, "score": 0.9}

    async def vad(self, pcm16: bytes) -> dict[str, Any]:
        return {"speech": bool(pcm16)}

    async def transcribe(self, pcm16: bytes, *, language: str, partial: bool) -> dict[str, Any]:
        return {"transcript": "What is HTML?", "language": "en"}

    async def synthesize(self, text: str, *, voice: str | None, speed: float) -> bytes:
        return b"RIFF" + bytes(128)

    async def cancel(self) -> None:
        self.cancelled = True

    async def close(self) -> None:
        return None


class FakeChat:
    cancelled = False

    async def stream(
        self,
        *,
        request_id: str,
        conversation_id: str,
        messages: list[dict[str, str]],
        personality: str,
    ) -> AsyncIterator[dict[str, Any]]:
        yield {"text": "HTML is the language for web page structure. "}
        await asyncio.sleep(0.02)
        yield {"text": "Browsers read it to create the document tree."}

    async def close(self) -> None:
        return None

    async def cancel(self) -> None:
        self.cancelled = True


def build_daemon() -> AlwaysOnVoiceDaemon:
    daemon = AlwaysOnVoiceDaemon()
    daemon.capture = FakeCapture()  # type: ignore[assignment]
    daemon.playback = FakePlayback()  # type: ignore[assignment]
    daemon.acoustic = FakeAcoustic()  # type: ignore[assignment]
    daemon.chat = FakeChat()  # type: ignore[assignment]
    return daemon


def test_daemon_state_machine_rejects_invalid_edges() -> None:
    state = DaemonStateMachine()
    with pytest.raises(InvalidDaemonTransition):
        state.transition(DaemonState.SPEAKING)
    state.transition(DaemonState.ALWAYS_ON_WAKE_MODE)
    state.transition(DaemonState.WAKE_DETECTED)


def test_control_classifier_keeps_stop_speaking_separate_from_sleep() -> None:
    classifier = DeterministicControlClassifier()
    assert classifier.classify("stop speaking").command is ControlCommand.STOP_SPEAKING  # type: ignore[union-attr]
    assert classifier.classify("stop listening").command is ControlCommand.SLEEP  # type: ignore[union-attr]
    assert classifier.classify("continue").command is ControlCommand.CONTINUE  # type: ignore[union-attr]
    assert classifier.classify("next").command is ControlCommand.CONTINUE  # type: ignore[union-attr]
    assert classifier.classify("repeat").command is ControlCommand.REPLAY  # type: ignore[union-attr]
    assert classifier.classify("open dashboard").command is ControlCommand.OPEN_DASHBOARD  # type: ignore[union-attr]


def test_bounded_queue_drops_oldest_and_tracks_metrics() -> None:
    async def run() -> None:
        queue: BoundedStageQueue[int] = BoundedStageQueue("frames", 2, QueueOverflowPolicy.DROP_OLDEST)
        assert queue.put_nowait(1)
        assert queue.put_nowait(2)
        assert queue.put_nowait(3)
        assert queue.metrics.dropped == 1
        assert await queue.get() == 2

    asyncio.run(run())


def test_numeric_portaudio_device_ids_are_preserved() -> None:
    assert normalize_device_id("12") == 12
    assert normalize_device_id(7) == 7
    assert normalize_device_id("USB microphone") == "USB microphone"


async def _async_value(value: dict[str, Any]) -> dict[str, Any]:
    return value


def test_silero_live_decisions_emit_start_and_end() -> None:
    async def run() -> None:
        daemon = build_daemon()
        await daemon.enable()
        await daemon._activate_conversation(ack=False)
        await daemon._check_live_vad(b"\x01\x00" * 16_000)
        assert daemon._silero_speaking is True
        daemon.acoustic.vad = lambda _: _async_value({"speech": False})  # type: ignore[method-assign]
        await daemon._check_live_vad(b"\x00\x00" * 16_000)
        await daemon._check_live_vad(b"\x00\x00" * 16_000)
        event_types = [event["type"] for event in daemon.events]
        assert "speech_started" in event_types
        assert "speech_ended" in event_types

    asyncio.run(run())


def test_stale_tts_is_rejected_and_replay_uses_safe_last_response() -> None:
    async def run() -> None:
        daemon = build_daemon()
        await daemon.enable()
        await daemon._activate_conversation(ack=False)
        assert not await daemon.enqueue_speech(
            "stale",
            interaction_id=daemon.interaction_id,
            generation_id="old-generation",
        )
        daemon.last_spoken_response = "Safe replay."
        await daemon.control(ControlRequest(command=ControlCommand.REPLAY))
        assert daemon.speech_queue.depth == 1

    asyncio.run(run())


def test_stop_cancels_active_turn_and_clears_queued_speech() -> None:
    async def run() -> None:
        daemon = build_daemon()
        await daemon.enable()
        await daemon._activate_conversation(ack=False)
        await daemon._transition(DaemonState.TRANSCRIBING)
        await daemon._transition(DaemonState.ROUTING)
        await daemon._transition(DaemonState.GENERATING)
        await daemon.enqueue_speech("old response")
        daemon.turn_task = asyncio.create_task(asyncio.sleep(60))
        await daemon._stop_speaking()
        assert daemon.turn_task.cancelled() or daemon.turn_task.cancelling()
        assert daemon.speech_queue.depth == 0
        assert daemon.chat.cancelled  # type: ignore[attr-defined]
        assert daemon.state.state is DaemonState.LISTENING

    asyncio.run(run())


def test_stop_while_idle_preserves_wake_mode() -> None:
    async def run() -> None:
        daemon = build_daemon()
        await daemon.enable()
        await daemon._stop_speaking()
        assert daemon.state.state is DaemonState.ALWAYS_ON_WAKE_MODE

    asyncio.run(run())


def test_daemon_clean_shutdown_awaits_owned_tasks() -> None:
    async def run() -> None:
        daemon = build_daemon()
        daemon.audio_task = asyncio.create_task(asyncio.sleep(60))
        daemon.speech_task = asyncio.create_task(asyncio.sleep(60))
        await daemon.close()
        assert daemon.audio_task.done()
        assert daemon.speech_task.done()
        assert daemon.capture.running is False
        assert daemon.playback.running is False

    asyncio.run(run())


def test_daemon_enable_sleep_wake_and_status() -> None:
    async def run() -> None:
        daemon = build_daemon()
        await daemon.enable()
        assert daemon.status()["state"] == DaemonState.ALWAYS_ON_WAKE_MODE.value
        assert daemon.status()["microphone_owned"] is True
        await daemon.control(ControlRequest(command=ControlCommand.SLEEP))
        assert daemon.status()["state"] == DaemonState.SLEEPING.value
        await daemon.control(ControlRequest(command=ControlCommand.WAKE))
        assert daemon.status()["conversation_active"] is True

    asyncio.run(run())


def test_daemon_final_transcript_streams_phrases_before_llm_completion() -> None:
    async def run() -> None:
        daemon = build_daemon()
        await daemon.enable()
        daemon.speech_task = asyncio.create_task(daemon._speech_loop())
        await daemon._activate_conversation(ack=False)
        await daemon._transcribe_and_route(AudioFrame((b"\x01\x00" * 16_000), 1, 0).pcm16)
        await asyncio.sleep(0.05)
        daemon.speech_task.cancel()
        assert daemon.final_transcript == "What is HTML?"
        event_types = [event["type"] for event in daemon.events]
        assert "display_chunk" in event_types
        assert "first_token" in event_types
        assert "phrase_ready" in event_types
        assert "tts_audio_ready" in event_types
        assert "tts_chunk_ready" in event_types
        assert "assistant_final" in event_types
        assert "response_completed" in event_types
        timeline = daemon.current_timeline.safe_snapshot()
        stamps = timeline["timestamps"]
        assert stamps["first_tts_audio_at"] <= stamps["llm_completed_at"]

    asyncio.run(run())
