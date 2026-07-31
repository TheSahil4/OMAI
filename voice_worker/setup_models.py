"""Explicit, resumable model setup and real local acoustic verification."""

import os
import urllib.request
from pathlib import Path

import numpy as np
import soundfile as sf
from faster_whisper import WhisperModel
from huggingface_hub import snapshot_download
from kokoro import KPipeline
from livekit.wakeword import WakeWordModel
from silero_vad import get_speech_timestamps, load_silero_vad

ROOT = Path(__file__).resolve().parents[1]
MODELS = ROOT / ".models" / "voice"
DATA = ROOT / ".data"
STT = MODELS / "faster-whisper" / "small"
KOKORO = MODELS / "kokoro"
WAKE = MODELS / "wakeword" / "hey_livekit.onnx"


def resample(samples: np.ndarray, source: int, target: int = 16_000) -> np.ndarray:
    indexes = np.arange(round(len(samples) * target / source)) * source / target
    return np.interp(indexes, np.arange(len(samples)), samples).astype(np.float32)


def main() -> None:
    DATA.mkdir(exist_ok=True)
    STT.parent.mkdir(parents=True, exist_ok=True)
    KOKORO.mkdir(parents=True, exist_ok=True)
    WAKE.parent.mkdir(parents=True, exist_ok=True)
    os.environ["HF_HOME"] = str(KOKORO)
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    if not (STT / "model.bin").is_file():
        snapshot_download("Systran/faster-whisper-small", local_dir=STT, max_workers=2)
    if not WAKE.is_file():
        urllib.request.urlretrieve(
            "https://raw.githubusercontent.com/livekit-examples/hello-wakeword/main/client/models/hey_livekit.onnx",
            WAKE,
        )
    pipeline = KPipeline(lang_code="a")
    chunks = [
        np.asarray(audio, dtype=np.float32)
        for _, _, audio in pipeline("Hello OMAI, tell me that voice mode is working.", voice="af_heart")
    ]
    samples = np.concatenate(chunks)
    assert samples.size and np.isfinite(samples).all()
    verification = DATA / "voice-setup.wav"
    sf.write(verification, samples, 24_000)
    speech = np.concatenate(
        [np.zeros(8_000, dtype=np.float32), resample(samples, 24_000), np.zeros(16_000, dtype=np.float32)]
    )
    vad = get_speech_timestamps(speech, load_silero_vad(onnx=True), sampling_rate=16_000)
    assert vad
    silence = get_speech_timestamps(
        np.zeros(32_000, dtype=np.float32), load_silero_vad(onnx=True), sampling_rate=16_000
    )
    assert not silence
    model = WhisperModel(str(STT), device="cpu", compute_type="int8", local_files_only=True)
    segments, _ = model.transcribe(str(verification), vad_filter=True)
    transcript = " ".join(segment.text.strip() for segment in segments).strip()
    assert transcript
    wake_audio = np.concatenate(
        [np.asarray(audio, dtype=np.float32) for _, _, audio in pipeline("Hey LiveKit", voice="af_heart")]
    )
    wake_audio = resample(wake_audio, 24_000)
    padded = np.concatenate([np.zeros(32_000, dtype=np.float32), wake_audio, np.zeros(32_000, dtype=np.float32)])
    detector = WakeWordModel(models=[str(WAKE)])
    positive = max(
        max(detector.predict(padded[index : index + 40_000]).values(), default=0.0)
        for index in range(0, len(padded) - 40_000 + 1, 1_600)
    )
    negative = max(detector.predict(np.zeros(40_000, dtype=np.float32)).values(), default=0.0)
    assert positive >= 0.6 and negative < 0.6
    verification.unlink(missing_ok=True)
    print(
        f"PASS stt='{transcript}' tts_samples={samples.size} vad_segments={len(vad)} wake={positive:.3f}/{negative:.3f}"
    )


if __name__ == "__main__":
    main()
