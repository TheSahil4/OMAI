"""Persistent PCM capture, endpointing, pre-roll, and local audio output."""

from __future__ import annotations

import asyncio
import io
import threading
import wave
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from time import monotonic
from typing import Any, Protocol

import numpy as np

from voice_worker.daemon_contracts import AudioFrame


def normalize_device_id(device: int | str | None) -> int | str | None:
    if isinstance(device, str):
        stripped = device.strip()
        if stripped == "":
            return None
        if stripped.isdecimal():
            return int(stripped)
        return stripped
    return device


class AudioCapture(Protocol):
    running: bool
    device_name: str | None

    async def start(self, consumer: Callable[[AudioFrame], None]) -> None: ...

    async def stop(self) -> None: ...

    def devices(self) -> list[dict[str, Any]]: ...

    async def select_device(self, device: int | str | None) -> None: ...


class AudioPlayback(Protocol):
    running: bool
    device_name: str | None

    async def start(self) -> None: ...

    async def play(self, wav: bytes, cancellation_epoch: int) -> None: ...

    def stop(self) -> None: ...

    def pause(self) -> None: ...

    def resume(self) -> None: ...

    async def close(self) -> None: ...

    def devices(self) -> list[dict[str, Any]]: ...

    async def select_device(self, device: int | str | None) -> None: ...


def resample_pcm16(pcm16: bytes, source_rate: int, target_rate: int) -> bytes:
    if source_rate == target_rate or not pcm16:
        return pcm16
    samples = np.frombuffer(pcm16, dtype=np.int16).astype(np.float32)
    target_size = max(1, round(samples.size * target_rate / source_rate))
    source_axis = np.linspace(0.0, 1.0, num=samples.size, endpoint=False)
    target_axis = np.linspace(0.0, 1.0, num=target_size, endpoint=False)
    output = np.interp(target_axis, source_axis, samples)
    return np.clip(output, -32768, 32767).astype(np.int16).tobytes()


class SoundDeviceCapture:
    """One long-lived PortAudio input stream; callbacks never perform inference."""

    def __init__(self, sample_rate: int = 16_000, frame_ms: int = 32, device: int | str | None = None) -> None:
        self.sample_rate = sample_rate
        self.frame_ms = frame_ms
        self.device = device
        self.device_id: int | str | None = normalize_device_id(device)
        self.running = False
        self.device_name: str | None = None
        self._stream: Any = None
        self._consumer: Callable[[AudioFrame], None] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._sequence = 0
        self._source_rate = sample_rate
        self.last_status: str | None = None
        self.last_frame_at = 0.0

    @staticmethod
    def _module() -> Any:
        try:
            import sounddevice  # type: ignore[import-untyped]
        except ImportError as exc:
            raise RuntimeError("sounddevice is required for daemon microphone ownership") from exc
        return sounddevice

    def devices(self) -> list[dict[str, Any]]:
        module = self._module()
        return [
            {
                "id": index,
                "name": str(item["name"]),
                "input_channels": int(item["max_input_channels"]),
                "output_channels": int(item["max_output_channels"]),
                "default_sample_rate": int(item["default_samplerate"]),
            }
            for index, item in enumerate(module.query_devices())
        ]

    async def select_device(self, device: int | str | None) -> None:
        was_running, consumer = self.running, self._consumer
        previous = self.device
        previous_id = self.device_id
        if was_running:
            await self.stop()
        self.device = normalize_device_id(device)
        self.device_id = self.device
        try:
            if was_running and consumer is not None:
                await self.start(consumer)
        except Exception:
            self.device = previous
            self.device_id = previous_id
            if was_running and consumer is not None:
                await self.start(consumer)
            raise

    def _deliver(self, data: bytes, status: object) -> None:
        if status:
            self.last_status = str(status)
        if self._consumer is None:
            return
        pcm = resample_pcm16(data, self._source_rate, self.sample_rate)
        self.last_frame_at = monotonic()
        self._sequence += 1
        self._consumer(
            AudioFrame(
                pcm16=pcm,
                sequence=self._sequence,
                monotonic_ms=monotonic() * 1_000,
                sample_rate=self.sample_rate,
            )
        )

    async def start(self, consumer: Callable[[AudioFrame], None]) -> None:
        if self.running:
            if consumer is not self._consumer:
                raise RuntimeError("microphone stream already has an owner")
            return
        module = self._module()
        details = module.query_devices(self.device, "input")
        if self.device is None:
            self.device_id = int(module.default.device[0])
        else:
            self.device_id = normalize_device_id(self.device)
        self.device_name = str(details["name"])
        self._source_rate = int(details["default_samplerate"])
        self._consumer = consumer
        self._loop = asyncio.get_running_loop()

        def callback(indata: bytes, _frames: int, _time: object, status: object) -> None:
            loop = self._loop
            if loop is not None and not loop.is_closed():
                loop.call_soon_threadsafe(self._deliver, bytes(indata), status)

        self._stream = module.RawInputStream(
            samplerate=self._source_rate,
            blocksize=max(1, round(self._source_rate * self.frame_ms / 1_000)),
            device=self.device,
            channels=1,
            dtype="int16",
            callback=callback,
        )
        await asyncio.to_thread(self._stream.start)
        self.running = True
        self.last_frame_at = monotonic()
        self.last_status = None

    async def stop(self) -> None:
        stream, self._stream = self._stream, None
        self.running = False
        if stream is not None:
            await asyncio.to_thread(stream.stop)
            await asyncio.to_thread(stream.close)


class SoundDevicePlayback:
    """One reusable PCM output stream with cooperative pause and cancellation."""

    def __init__(self, sample_rate: int = 24_000, device: int | str | None = None) -> None:
        self.sample_rate = sample_rate
        self.device = device
        self.device_id: int | str | None = normalize_device_id(device)
        self.device_name: str | None = None
        self.running = False
        self._stream: Any = None
        self._paused = threading.Event()
        self._stop_epoch = 0
        self._lock = asyncio.Lock()

    @staticmethod
    def _module() -> Any:
        try:
            import sounddevice  # type: ignore[import-untyped]
        except ImportError as exc:
            raise RuntimeError("sounddevice is required for daemon audio playback") from exc
        return sounddevice

    def devices(self) -> list[dict[str, Any]]:
        module = self._module()
        return [
            {"id": index, "name": str(item["name"]), "output_channels": int(item["max_output_channels"])}
            for index, item in enumerate(module.query_devices())
            if int(item["max_output_channels"]) > 0
        ]

    async def select_device(self, device: int | str | None) -> None:
        previous = self.device
        previous_id = self.device_id
        await self.close()
        self.device = normalize_device_id(device)
        self.device_id = self.device
        try:
            await self.start()
        except Exception:
            self.device = previous
            self.device_id = previous_id
            await self.start()
            raise

    async def start(self) -> None:
        if self.running:
            return
        module = self._module()
        details = module.query_devices(self.device, "output")
        if self.device is None:
            self.device_id = int(module.default.device[1])
        else:
            self.device_id = normalize_device_id(self.device)
        self.device_name = str(details["name"])
        self._stream = module.RawOutputStream(
            samplerate=self.sample_rate,
            device=self.device,
            channels=1,
            dtype="int16",
        )
        await asyncio.to_thread(self._stream.start)
        self.running = True

    @staticmethod
    def _decode(wav_bytes: bytes, target_rate: int) -> bytes:
        with wave.open(io.BytesIO(wav_bytes), "rb") as source:
            if source.getnchannels() != 1 or source.getsampwidth() != 2:
                raise ValueError("playback requires mono PCM16 WAV")
            frames = source.readframes(source.getnframes())
            return resample_pcm16(frames, source.getframerate(), target_rate)

    async def play(self, wav: bytes, cancellation_epoch: int) -> None:
        async with self._lock:
            await self.start()
            pcm = self._decode(wav, self.sample_rate)
            epoch = self._stop_epoch

            def write() -> None:
                assert self._stream is not None
                chunk_size = self.sample_rate * 2 // 50
                for offset in range(0, len(pcm), chunk_size):
                    if epoch != self._stop_epoch or cancellation_epoch < self._stop_epoch:
                        raise asyncio.CancelledError
                    while self._paused.is_set():
                        if epoch != self._stop_epoch:
                            raise asyncio.CancelledError
                        threading.Event().wait(0.02)
                    self._stream.write(pcm[offset : offset + chunk_size])

            await asyncio.to_thread(write)

    def stop(self) -> None:
        self._stop_epoch += 1
        self._paused.clear()
        if self._stream is not None:
            try:
                self._stream.abort()
                self._stream.start()
            except Exception:
                self.running = False

    def pause(self) -> None:
        self._paused.set()

    def resume(self) -> None:
        self._paused.clear()

    async def close(self) -> None:
        stream, self._stream = self._stream, None
        self.running = False
        if stream is not None:
            await asyncio.to_thread(stream.stop)
            await asyncio.to_thread(stream.close)


class PreRollBuffer:
    def __init__(self, sample_rate: int, milliseconds: int) -> None:
        bytes_per_frame = sample_rate * 2 * 32 // 1_000
        self._frames: deque[bytes] = deque(maxlen=max(1, milliseconds * 2 * sample_rate // (bytes_per_frame * 1_000)))

    def append(self, frame: AudioFrame) -> None:
        self._frames.append(frame.pcm16)

    def snapshot(self) -> list[bytes]:
        return list(self._frames)


@dataclass(frozen=True, slots=True)
class EndpointEvent:
    type: str
    probability: float
    threshold: float


class AdaptiveEndpointDetector:
    """Low-cost streaming gate; final audio is still validated by Silero/Whisper."""

    def __init__(
        self,
        frame_ms: int = 32,
        min_speech_ms: int = 224,
        silence_ms: int = 576,
        min_rms: float = 0.004,
        max_utterance_seconds: float = 30.0,
    ) -> None:
        self.frame_ms = frame_ms
        self.min_speech_frames = max(1, min_speech_ms // frame_ms)
        self.silence_frames = max(1, silence_ms // frame_ms)
        self.max_frames = max(1, round(max_utterance_seconds * 1_000 / frame_ms))
        self.min_rms = min_rms
        self.noise_floor = min_rms / 2
        self.speech_frames = 0
        self.silence_count = 0
        self.total_frames = 0
        self.speaking = False

    def reset(self) -> None:
        self.speech_frames = self.silence_count = self.total_frames = 0
        self.speaking = False

    def process(self, frame: AudioFrame) -> EndpointEvent | None:
        samples = np.frombuffer(frame.pcm16, dtype=np.int16).astype(np.float32) / 32768
        rms = float(np.sqrt(np.mean(np.square(samples)))) if samples.size else 0.0
        if not self.speaking:
            self.noise_floor = 0.98 * self.noise_floor + 0.02 * min(rms, self.min_rms * 3)
        threshold = max(self.min_rms, self.noise_floor * 2.8)
        probability = min(1.0, rms / max(threshold, 1e-6))
        speech = rms >= threshold
        self.total_frames += 1
        if speech:
            self.speech_frames += 1
            self.silence_count = 0
            if not self.speaking and self.speech_frames >= self.min_speech_frames:
                self.speaking = True
                return EndpointEvent("speech_start", probability, threshold)
        elif self.speaking:
            self.silence_count += 1
            if self.silence_count >= self.silence_frames:
                self.speaking = False
                return EndpointEvent("speech_end", probability, threshold)
        else:
            self.speech_frames = 0
        if self.speaking and self.total_frames >= self.max_frames:
            self.speaking = False
            return EndpointEvent("max_duration", probability, threshold)
        return None
