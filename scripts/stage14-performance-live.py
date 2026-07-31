"""Live local Stage 14 latency and acoustic-contract benchmark."""

from __future__ import annotations

import io
import json
import time
import uuid

import httpx
import numpy as np
import soundfile as sf

BASE = "http://127.0.0.1:8000"


def wav(samples: np.ndarray, rate: int = 16_000) -> bytes:
    output = io.BytesIO()
    sf.write(output, samples.astype(np.float32), rate, format="WAV", subtype="PCM_16")
    return output.getvalue()


def resample(samples: np.ndarray, source_rate: int, target_rate: int = 16_000) -> np.ndarray:
    positions = np.arange(round(samples.size * target_rate / source_rate)) * source_rate / target_rate
    return np.interp(positions, np.arange(samples.size), samples).astype(np.float32)


def post_audio(client: httpx.Client, endpoint: str, samples: np.ndarray) -> tuple[dict[str, object], float]:
    started = time.perf_counter()
    response = client.post(
        f"{BASE}/api/v1/voice/{endpoint}",
        files={"audio": ("sample.wav", wav(samples), "audio/wav")},
    )
    response.raise_for_status()
    return response.json(), (time.perf_counter() - started) * 1_000


def main() -> None:
    metrics: dict[str, object] = {}
    with httpx.Client(timeout=180) as client:
        synthesis_started = time.perf_counter()
        wake_audio = client.post(
            f"{BASE}/api/v1/voice/synthesize",
            data={"text": "Hey LiveKit", "voice": "af_heart"},
        )
        wake_audio.raise_for_status()
        metrics["wake_sample_tts_ms"] = round((time.perf_counter() - synthesis_started) * 1_000, 1)
        samples, rate = sf.read(io.BytesIO(wake_audio.content), dtype="float32")
        wake_samples = resample(np.asarray(samples), rate)
        positive, wake_ms = post_audio(client, "wake", wake_samples)
        negative, negative_ms = post_audio(client, "wake", np.zeros(40_000, dtype=np.float32))
        metrics.update(
            wake_positive=positive,
            wake_positive_ms=round(wake_ms, 1),
            wake_negative=negative,
            wake_negative_ms=round(negative_ms, 1),
        )

        speech = np.concatenate([np.zeros(8_000, dtype=np.float32), wake_samples, np.zeros(12_000, dtype=np.float32)])
        vad, vad_ms = post_audio(client, "vad", speech)
        silence, silence_ms = post_audio(client, "vad", np.zeros(16_000, dtype=np.float32))
        metrics.update(
            vad_speech=vad.get("speech"),
            vad_speech_ms=round(vad_ms, 1),
            vad_silence=silence.get("speech"),
            vad_silence_ms=round(silence_ms, 1),
        )
        started = time.perf_counter()
        transcription = client.post(
            f"{BASE}/api/v1/voice/transcribe",
            files={"audio": ("speech.wav", wav(wake_samples), "audio/wav")},
            data={"language": "auto"},
        )
        transcription.raise_for_status()
        transcript_body = transcription.json()
        metrics["stt_ms"] = round((time.perf_counter() - started) * 1_000, 1)
        metrics["stt_characters"] = len(str(transcript_body.get("transcript", "")))

        request_id = str(uuid.uuid4())
        body = {
            "request_id": request_id,
            "messages": [{"role": "user", "content": "What is HTML?"}],
            "stream": True,
            "idempotent": True,
            "max_tokens": 64,
            "metadata": {
                "source": "voice-chat",
                "user_id": "performance-test",
                "session_id": "performance-test",
            },
            "privacy_classification": "PRIVATE",
        }
        started = time.perf_counter()
        first_token_ms: float | None = None
        first_audio_ms: float | None = None
        first_segment = ""
        first_audio_bytes = 0
        answer = ""
        with client.stream(
            "POST",
            f"{BASE}/api/v1/ai/inference/local/stream",
            json=body,
            headers={"Accept": "application/x-ndjson"},
        ) as response:
            response.raise_for_status()
            for line in response.iter_lines():
                if not line:
                    continue
                event = json.loads(line)
                if first_token_ms is None and event.get("text"):
                    first_token_ms = (time.perf_counter() - started) * 1_000
                answer += event.get("text", "")
                if not first_segment and len(answer) >= 36:
                    candidate = answer[:44]
                    boundary = max(candidate.rfind(", "), candidate.rfind("; "), candidate.rfind(" "))
                    if boundary >= 28:
                        first_segment = candidate[:boundary].strip()
                        metrics["first_segment_ready_ms"] = round((time.perf_counter() - started) * 1_000, 1)
                        tts = client.post(
                            f"{BASE}/api/v1/voice/synthesize",
                            data={"text": first_segment, "voice": "af_heart", "speed": "1.08"},
                        )
                        tts.raise_for_status()
                        first_audio_ms = (time.perf_counter() - started) * 1_000
                        first_audio_bytes = len(tts.content)
        metrics["ollama_first_token_ms"] = round(first_token_ms or 0.0, 1)
        metrics["ollama_total_ms"] = round((time.perf_counter() - started) * 1_000, 1)
        metrics["answer_characters"] = len(answer)

        metrics["first_audio_ready_ms"] = round(first_audio_ms or 0.0, 1)
        metrics["first_sentence_audio_bytes"] = first_audio_bytes
        metrics["first_segment_characters"] = len(first_segment)

    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    main()
