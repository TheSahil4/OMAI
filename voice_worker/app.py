"""Loopback worker for Python 3.12-only local voice models."""

import asyncio
import io
import os
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

import numpy as np
import soundfile as sf
from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import Response

ROOT = Path(__file__).resolve().parents[1]
MODELS = Path(os.getenv("VOICE_MODELS_DIR", ROOT / ".models" / "voice")).resolve()
STT_MODEL = os.getenv("VOICE_STT_MODEL", "small")
STT_CACHE = Path(os.getenv("VOICE_STT_CACHE_DIR", MODELS / "faster-whisper"))
KOKORO_CACHE = Path(os.getenv("VOICE_TTS_CACHE_DIR", MODELS / "kokoro"))
WAKE_MODEL = Path(os.getenv("VOICE_WAKEWORD_MODEL", MODELS / "wakeword" / "hey_livekit.onnx"))
VOICE = os.getenv("VOICE_TTS_VOICE", "af_heart")
TOKEN = os.getenv("VOICE_WORKER_TOKEN", "")
MAX_AUDIO = int(os.getenv("VOICE_MAX_AUDIO_BYTES", "10485760"))
MAX_TEXT = int(os.getenv("VOICE_MAX_TTS_CHARACTERS", "4000"))
WAKE_THRESHOLD = float(os.getenv("VOICE_WAKE_THRESHOLD", "0.55"))
VAD_THRESHOLD = float(os.getenv("VOICE_VAD_THRESHOLD", "0.4"))


class Runtime:
    def __init__(self) -> None:
        self.whisper: Any = None
        self.kokoro: Any = None
        self.wake: Any = None
        self.vad: Any = None
        self.heavy_lock = asyncio.Lock()
        self.vad_lock = asyncio.Lock()
        self.wake_lock = asyncio.Lock()
        self.cancel = asyncio.Event()

    def load_stt(self) -> Any:
        if self.whisper is None:
            model_path = Path(STT_MODEL)
            if model_path.is_absolute() and not (model_path / "model.bin").is_file():
                raise FileNotFoundError(f"Faster-Whisper model is missing: {model_path / 'model.bin'}")
            from faster_whisper import WhisperModel

            self.whisper = WhisperModel(
                STT_MODEL, device="cpu", compute_type="int8", download_root=str(STT_CACHE), local_files_only=True
            )
        return self.whisper

    def load_tts(self) -> Any:
        if self.kokoro is None:
            if not KOKORO_CACHE.is_dir() or not any(KOKORO_CACHE.rglob("*.pth")):
                raise FileNotFoundError(f"Kokoro model is missing below: {KOKORO_CACHE}")
            os.environ.setdefault("HF_HOME", str(KOKORO_CACHE))
            from kokoro import KPipeline

            self.kokoro = KPipeline(lang_code="a")
        return self.kokoro

    def load_wake(self) -> Any:
        if self.wake is None:
            if not WAKE_MODEL.is_file():
                raise FileNotFoundError(WAKE_MODEL)
            from livekit.wakeword import WakeWordModel

            self.wake = WakeWordModel(models=[str(WAKE_MODEL)])
        return self.wake

    def load_vad(self) -> Any:
        if self.vad is None:
            from silero_vad import load_silero_vad

            self.vad = load_silero_vad(onnx=True)
        return self.vad

    def warmup(self) -> None:
        self.load_wake()
        self.load_vad()
        self.load_stt()
        self.load_tts()


runtime = Runtime()


def authorize(token: str | None) -> None:
    if TOKEN and token != TOKEN:
        raise HTTPException(status_code=401, detail="invalid worker token")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    MODELS.mkdir(parents=True, exist_ok=True)
    yield
    runtime.cancel.set()
    runtime.whisper = runtime.kokoro = runtime.wake = runtime.vad = None


app = FastAPI(title="OMAI Voice Worker", lifespan=lifespan)


@app.get("/health")
async def health(x_voice_token: str | None = Header(default=None)) -> dict[str, str]:
    authorize(x_voice_token)
    stt_available = any(STT_CACHE.rglob("model.bin"))
    tts_available = KOKORO_CACHE.exists() and any(KOKORO_CACHE.rglob("*.pth"))
    return {
        "worker": "READY",
        "stt": "READY" if runtime.whisper is not None else "AVAILABLE" if stt_available else "MISSING",
        "tts": "READY" if runtime.kokoro is not None else "AVAILABLE" if tts_available else "MISSING",
        "vad": "READY" if runtime.vad is not None else "AVAILABLE",
        "wake_word": "READY" if runtime.wake is not None else "AVAILABLE" if WAKE_MODEL.is_file() else "MISSING",
    }


@app.post("/warmup")
async def warmup(x_voice_token: str | None = Header(default=None)) -> dict[str, str]:
    authorize(x_voice_token)
    try:
        async with runtime.heavy_lock:
            await asyncio.to_thread(runtime.warmup)
    except (FileNotFoundError, ImportError, OSError, RuntimeError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"status": "READY"}


@app.post("/transcribe")
async def transcribe(
    audio: Annotated[UploadFile, File()],
    language: Annotated[str, Form()] = "auto",
    x_voice_token: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    authorize(x_voice_token)
    data = await audio.read(MAX_AUDIO + 1)
    if len(data) > MAX_AUDIO:
        raise HTTPException(status_code=413, detail="audio too large")

    def run() -> dict[str, Any]:
        segments, info = runtime.load_stt().transcribe(
            io.BytesIO(data),
            language=None if language == "auto" else language,
            vad_filter=True,
            beam_size=1,
            best_of=1,
            condition_on_previous_text=False,
            word_timestamps=False,
        )
        items = list(segments)
        return {
            "transcript": " ".join(item.text.strip() for item in items).strip(),
            "language": info.language,
            "language_probability": info.language_probability,
            "duration_seconds": getattr(info, "duration", None),
            "timestamps": [[item.start, item.end, item.text.strip()] for item in items],
            "final": True,
        }

    async with runtime.heavy_lock:
        return await asyncio.to_thread(run)


@app.post("/synthesize")
async def synthesize(
    text: str = Form(min_length=1),
    voice: str = Form(default=VOICE),
    speed: float = Form(default=1.0, ge=0.75, le=1.5),
    x_voice_token: str | None = Header(default=None),
) -> Response:
    authorize(x_voice_token)
    if len(text) > MAX_TEXT or re.search(r"(?i)(password|api[_-]?key|token|secret)\s*[:=]", text):
        raise HTTPException(status_code=400, detail="unsafe TTS input")
    runtime.cancel.clear()

    def run() -> bytes:
        chunks: list[np.ndarray] = []
        for _, _, audio in runtime.load_tts()(re.sub(r"https?://\S+", " link ", text), voice=voice, speed=speed):
            if runtime.cancel.is_set():
                raise RuntimeError("cancelled")
            chunks.append(np.asarray(audio, dtype=np.float32))
        samples = np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)
        if not samples.size or not np.isfinite(samples).all():
            raise RuntimeError("invalid synthesized audio")
        output = io.BytesIO()
        sf.write(output, samples, 24000, format="WAV", subtype="PCM_16")
        return output.getvalue()

    async with runtime.heavy_lock:
        wav = await asyncio.to_thread(run)
    return Response(wav, media_type="audio/wav", headers={"X-Sample-Rate": "24000"})


@app.post("/cancel")
async def cancel(x_voice_token: str | None = Header(default=None)) -> dict[str, bool]:
    authorize(x_voice_token)
    runtime.cancel.set()
    return {"cancelled": True}


@app.post("/vad")
async def vad(
    audio: Annotated[UploadFile, File()], x_voice_token: Annotated[str | None, Header()] = None
) -> dict[str, Any]:
    authorize(x_voice_token)
    data = await audio.read(MAX_AUDIO + 1)
    samples, rate = sf.read(io.BytesIO(data), dtype="float32")
    if rate != 16000:
        raise HTTPException(status_code=400, detail="VAD requires 16kHz audio")
    from silero_vad import get_speech_timestamps

    rms = float(np.sqrt(np.mean(np.square(samples)))) if samples.size else 0.0
    threshold = max(0.32, VAD_THRESHOLD - 0.05) if rms < 0.012 else VAD_THRESHOLD
    async with runtime.vad_lock:
        timestamps = await asyncio.to_thread(
            get_speech_timestamps,
            samples,
            runtime.load_vad(),
            sampling_rate=rate,
            threshold=threshold,
            min_speech_duration_ms=200,
            min_silence_duration_ms=500,
            speech_pad_ms=120,
        )
    return {"speech": bool(timestamps), "timestamps": timestamps}


@app.post("/wake")
async def wake(
    audio: Annotated[UploadFile, File()], x_voice_token: Annotated[str | None, Header()] = None
) -> dict[str, Any]:
    authorize(x_voice_token)
    samples, rate = sf.read(io.BytesIO(await audio.read(MAX_AUDIO + 1)), dtype="float32")
    if rate != 16000:
        raise HTTPException(status_code=400, detail="wake word requires 16kHz audio")
    rms = float(np.sqrt(np.mean(np.square(samples)))) if samples.size else 0.0
    if rms < 0.0015:
        return {"detected": False, "score": 0.0}
    if rms < 0.05:
        samples = np.clip(samples * min(2.5, 0.05 / max(rms, 1e-6)), -1.0, 1.0)
    model = runtime.load_wake()
    window, step = 40_000, 4_000
    samples = np.pad(samples, (16_000, 16_000))
    scores = (
        model.predict(samples[index : index + window]) for index in range(0, max(1, len(samples) - window + 1), step)
    )
    async with runtime.wake_lock:
        score = max((max(map(float, item.values()), default=0.0) for item in scores), default=0.0)
    return {"detected": score >= WAKE_THRESHOLD, "score": score}
