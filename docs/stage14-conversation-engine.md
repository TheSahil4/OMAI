# Stage 14 conversation engine

The conversation engine augments the existing Stage 14 pipeline; it does not replace voice providers, routing, or chat.

- `ConversationManager` creates a deterministic per-turn plan and retains only language and turn counters.
- `IntentRouter` selects chat, coding, research, math, automation, tutorial, memory, continuation, or stop intent without model latency.
- `ConversationWindowManager` retains six recent messages and creates a bounded, secret-redacted summary of older turns.
- `ResponseModeEngine` selects personality, output budget, spoken speed, continuation behavior, and multipart behavior.
- `ResponseVerifier` requires clarification for ambiguous consequential actions.
- `ConversationAnalytics` keeps at most 1,000 content-free latency and interaction records in memory.
- `ConversationSpeech` removes code, logs, stack traces, URLs, and Markdown from spoken output while preserving the full answer on screen.

Voice requests continue through PromptRegistry and RuntimeManager. Coding, document/RAG, research, tool, and memory plans are executed by their existing orchestration routes rather than a voice-only agent. The browser maintains a 20-second follow-up window after playback; wake-word mode resumes after that window expires.

Local analytics are available at `GET /api/v1/voice/conversation/analytics`. No transcript or audio content is returned or retained.

## Wake word and local audio

The installed wake model is `.models/voice/wakeword/hey_livekit.onnx`, so the configured and displayed wake phrase is **Hey LiveKit**. A future Hey OMAI model can replace it by configuring a matching ONNX artifact and phrase; renaming the current model is not sufficient.

Silero VAD participates in live speech-start and speech-end decisions. Audio queues, pre-roll, partial transcription windows, and utterance duration are bounded. Faster-Whisper, Silero, and Kokoro are cached by the long-running local worker.

Windows audio currently uses a documented half-duplex safety mode. Microphone frames are excluded from recognition while OMAI playback is active, then listening resumes immediately when playback stops. The dashboard's **Stop speaking** control remains the reliable interruption mechanism during playback. This is self-audio prevention, not a claim of acoustic echo cancellation.

## Local lifecycle and verification

From the repository root:

```powershell
.\scripts\omai-start.ps1
.\scripts\omai-status.ps1
.\scripts\omai-stop.ps1
```

If status reports that the supervisor token is inaccessible, keep the supervisor stopped and run the explicit same-user repair:

```powershell
.\scripts\omai-repair.ps1 -RepairTokenAccess
```

The repair grants the current Windows identity access to the existing token file. It neither prints nor silently deletes the token, and reports when administrator intervention is required.

Physical device verification:

```powershell
.\.venv-voice\Scripts\python.exe -c "import sounddevice as sd; print(sd.query_devices()); print('Default:', sd.default.device)"
.\scripts\omai-start.ps1
```

In the Voice Dashboard, confirm the selected microphone and speaker, say “Hey LiveKit”, complete a short turn, use **Stop speaking**, then use **Replay**. Verify that listening resumes after playback and finish with `.\scripts\omai-stop.ps1`.
