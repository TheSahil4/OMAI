/* eslint-disable */
// @ts-nocheck -- Web Audio runtime adapter is exercised through its public event contract.
import { API_BASE_URL } from "../api";
import {
  firstSpeakableSegment,
  prepareSpokenText,
  speakingSpeedFor,
} from "./ConversationSpeech";

export const ALWAYS_VOICE_STATES = Object.freeze({
  DISABLED: "DISABLED",
  PERMISSION_REQUIRED: "PERMISSION_REQUIRED",
  PERMISSION_PENDING: "PERMISSION_PENDING",
  INITIALIZING: "INITIALIZING",
  WAKE_LISTENING: "WAKE_LISTENING",
  WAKE_DETECTED: "WAKE_DETECTED",
  CAPTURING: "CAPTURING",
  SPEECH_ENDING: "SPEECH_ENDING",
  TRANSCRIBING: "TRANSCRIBING",
  THINKING: "THINKING",
  SPEAKING: "SPEAKING",
  REARMING: "REARMING",
  INTERRUPTED: "INTERRUPTED",
  DEGRADED: "DEGRADED",
  ERROR: "ERROR",
});

const SAMPLE_RATE = 16_000;
const WAKE_SAMPLES = 40_000;
const MAX_UTTERANCE_SAMPLES = SAMPLE_RATE * 30;
const NO_SPEECH_TIMEOUT_MS = 7_000;
const CONVERSATION_TIMEOUT_MS = 20_000;
const VAD_INTERVAL_SAMPLES = SAMPLE_RATE / 4;
const VAD_WINDOW_SAMPLES = SAMPLE_RATE * 5;

export class AlwaysListeningVoiceController extends EventTarget {
  constructor({
    submitChat,
    mediaDevices = navigator.mediaDevices,
    fetcher = globalThis.fetch.bind(globalThis),
    audioContextFactory = null,
  }) {
    super();
    this.submitChat = submitChat;
    this.mediaDevices = mediaDevices;
    this.fetcher = fetcher;
    this.audioContextFactory =
      audioContextFactory ?? (() => new AudioContext());
    this.state = ALWAYS_VOICE_STATES.DISABLED;
    this.enabled = false;
    this.stream = null;
    this.context = null;
    this.processor = null;
    this.source = null;
    this.frames = [];
    this.totalSamples = 0;
    this.wakeBuffer = new Float32Array(0);
    this.analysisPending = false;
    this.finalizing = false;
    this.captureStartedAt = 0;
    this.lastVadSampleCount = 0;
    this.conversationActive = false;
    this.conversationDeadline = 0;
    this.interactionStartedAt = 0;
    this.hasSpeech = false;
    this.silenceChecks = 0;
    this.interactionId = null;
    this.audio = null;
    this.playbackSource = null;
    this.playbackCancelled = false;
    this.lastTranscript = "";
    this.lastResponse = "";
    this.lastError = "";
    this.diagnostics = [];
    this.bargeIn = true;
    this.speakingSpeed = 1;
  }

  snapshot() {
    return {
      state: this.state,
      enabled: this.enabled,
      transcript: this.lastTranscript,
      response: this.lastResponse,
      error: this.lastError,
      interactionId: this.interactionId,
      diagnostics: this.diagnostics.slice(-20),
    };
  }

  async enable() {
    if (this.enabled) return;
    this.enabled = true;
    this.#transition(ALWAYS_VOICE_STATES.PERMISSION_PENDING);
    try {
      this.stream = await this.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
          channelCount: 1,
        },
      });
      this.#transition(ALWAYS_VOICE_STATES.INITIALIZING);
      const health = await this.fetcher(`${API_BASE_URL}/api/v1/voice/health`);
      if (!health.ok) throw new Error("Voice service unavailable");
      const warmup = await this.fetcher(`${API_BASE_URL}/api/v1/voice/warmup`, {
        method: "POST",
      });
      if (!warmup.ok) throw new Error("Voice model warm-up failed");
      this.context = this.audioContextFactory();
      await this.context.resume();
      this.source = this.context.createMediaStreamSource(this.stream);
      this.processor = this.context.createScriptProcessor(4096, 1, 1);
      this.processor.onaudioprocess = (event) =>
        this.#onAudio(event.inputBuffer.getChannelData(0));
      this.source.connect(this.processor);
      this.processor.connect(this.context.destination);
      this.#rearm();
    } catch (error) {
      this.lastError =
        error instanceof Error ? error.message : "Microphone unavailable";
      this.#transition(
        error?.name === "NotAllowedError"
          ? ALWAYS_VOICE_STATES.PERMISSION_REQUIRED
          : ALWAYS_VOICE_STATES.DEGRADED,
      );
    }
  }

  disable() {
    this.enabled = false;
    this.stopSpeaking();
    if (this.processor) this.processor.onaudioprocess = null;
    this.processor?.disconnect();
    this.source?.disconnect();
    this.stream?.getTracks().forEach((track) => track.stop());
    void this.context?.close();
    this.stream = this.context = this.processor = this.source = null;
    this.frames = [];
    this.totalSamples = 0;
    this.conversationActive = false;
    this.conversationDeadline = 0;
    this.#transition(ALWAYS_VOICE_STATES.DISABLED);
  }

  async reconnect() {
    this.disable();
    await this.enable();
  }

  stopSpeaking(rearm = true) {
    if (!this.audio && !this.playbackSource) return false;
    this.playbackCancelled = true;
    if (this.playbackSource) {
      try {
        this.playbackSource.stop();
      } catch {
        // The source may already have reached its natural end.
      }
      this.playbackSource.disconnect();
      this.playbackSource = null;
    }
    if (this.audio) {
      this.audio.pause();
      this.audio.currentTime = 0;
      URL.revokeObjectURL(this.audio.src);
      this.audio = null;
    }
    void this.fetcher(`${API_BASE_URL}/api/v1/voice/cancel`, {
      method: "POST",
    });
    if (this.enabled && rearm) this.#rearm();
    return true;
  }

  #onAudio(input) {
    if (!this.enabled) return;
    const frame = this.#resample(input, this.context.sampleRate);
    if (this.state === ALWAYS_VOICE_STATES.WAKE_LISTENING) {
      this.wakeBuffer = this.#append(this.wakeBuffer, frame, WAKE_SAMPLES);
      if (this.wakeBuffer.length >= WAKE_SAMPLES && !this.analysisPending)
        void this.#checkWake();
      return;
    }
    if (this.state === ALWAYS_VOICE_STATES.CAPTURING) {
      this.frames.push(frame);
      this.totalSamples += frame.length;
      const total = this.totalSamples;
      if (
        !this.analysisPending &&
        total >= SAMPLE_RATE / 2 &&
        total - this.lastVadSampleCount >= VAD_INTERVAL_SAMPLES
      )
        void this.#checkVad(total);
      if (total >= MAX_UTTERANCE_SAMPLES) void this.#finalize();
      return;
    }
    if (this.state === ALWAYS_VOICE_STATES.SPEAKING && this.bargeIn) {
      this.wakeBuffer = this.#append(this.wakeBuffer, frame, SAMPLE_RATE);
      if (!this.analysisPending && this.wakeBuffer.length >= SAMPLE_RATE)
        void this.#checkBargeIn();
    }
  }

  async #checkWake() {
    this.analysisPending = true;
    try {
      const result = await this.#audioRequest("wake", this.wakeBuffer);
      if (
        result.detected &&
        this.state === ALWAYS_VOICE_STATES.WAKE_LISTENING
      ) {
        this.interactionId = crypto.randomUUID();
        this.interactionStartedAt = performance.now();
        this.conversationActive = true;
        this.#log("wake_detected", { confidence: result.score });
        this.#transition(ALWAYS_VOICE_STATES.WAKE_DETECTED);
        this.frames = [this.wakeBuffer.slice(-SAMPLE_RATE / 2)];
        this.totalSamples = this.frames[0].length;
        this.hasSpeech = false;
        this.silenceChecks = 0;
        this.playbackCancelled = false;
        this.captureStartedAt = Date.now();
        this.lastVadSampleCount = 0;
        this.#transition(ALWAYS_VOICE_STATES.CAPTURING);
      }
    } catch (error) {
      this.#degrade(error);
    } finally {
      this.analysisPending = false;
    }
  }

  async #checkVad(total) {
    this.analysisPending = true;
    this.lastVadSampleCount = total;
    try {
      const merged = this.#mergeFrames();
      const audio = merged.slice(-VAD_WINDOW_SAMPLES);
      const result = await this.#audioRequest("vad", audio);
      if (result.speech) {
        this.hasSpeech = true;
        const end = Math.max(
          ...result.timestamps.map((item) => item.end ?? item[1] ?? 0),
        );
        this.silenceChecks =
          audio.length - end > SAMPLE_RATE * 0.55 ? this.silenceChecks + 1 : 0;
      } else if (this.hasSpeech) {
        this.silenceChecks += 1;
      }
      if (this.hasSpeech && this.silenceChecks >= 2) await this.#finalize();
      else if (
        !this.hasSpeech &&
        Date.now() - this.captureStartedAt >=
          (this.conversationActive
            ? CONVERSATION_TIMEOUT_MS
            : NO_SPEECH_TIMEOUT_MS)
      ) {
        if (this.conversationActive) {
          this.#log("conversation_timeout");
          this.conversationActive = false;
          this.#rearm(false);
        } else {
          this.lastError = "No speech detected";
          this.#log("no_speech_timeout");
          this.#emit();
          this.#rearm(false);
        }
      }
    } catch (error) {
      this.#degrade(error);
    } finally {
      this.analysisPending = false;
    }
  }

  async #checkBargeIn() {
    this.analysisPending = true;
    try {
      const result = await this.#audioRequest("vad", this.wakeBuffer);
      if (result.speech && this.state === ALWAYS_VOICE_STATES.SPEAKING) {
        this.#transition(ALWAYS_VOICE_STATES.INTERRUPTED);
        this.stopSpeaking(false);
        this.frames = [this.wakeBuffer];
        this.totalSamples = this.wakeBuffer.length;
        this.hasSpeech = true;
        this.silenceChecks = 0;
        this.#transition(ALWAYS_VOICE_STATES.CAPTURING);
      }
    } finally {
      this.analysisPending = false;
    }
  }

  async #finalize() {
    if (this.state !== ALWAYS_VOICE_STATES.CAPTURING || this.finalizing) return;
    this.finalizing = true;
    this.#transition(ALWAYS_VOICE_STATES.SPEECH_ENDING);
    const samples = this.#mergeFrames();
    this.frames = [];
    this.totalSamples = 0;
    this.#log("utterance_finalized", {
      durationSeconds: samples.length / SAMPLE_RATE,
      mimeType: "audio/wav",
      sampleRate: SAMPLE_RATE,
    });
    if (!this.hasSpeech) {
      this.finalizing = false;
      return this.#rearm();
    }
    try {
      this.#transition(ALWAYS_VOICE_STATES.TRANSCRIBING);
      this.#log("stt_request", { sampleCount: samples.length });
      const transcription = await this.#audioRequest("transcribe", samples, {
        language: "auto",
      });
      if (!transcription.transcript?.trim())
        throw new Error("No speech was transcribed");
      this.lastTranscript = transcription.transcript.trim();
      this.speakingSpeed = speakingSpeedFor(this.lastTranscript);
      this.#log("stt_complete", {
        transcriptLength: this.lastTranscript.length,
      });
      this.#emit();
      if (
        /^(stop|stop speaking|quiet|cancel)[.!?]?$/i.test(this.lastTranscript)
      ) {
        this.#log("conversation_interrupted");
        this.#rearm(true);
        return;
      }
      this.#transition(ALWAYS_VOICE_STATES.THINKING);
      this.#log("chat_request");
      let streamed = "";
      let spokenPrefix = "";
      let earlyError = null;
      let earlyPlayback = null;
      const answer = await this.submitChat(this.lastTranscript, (chunk) => {
        streamed += chunk;
        if (streamed === chunk)
          this.#log("first_ollama_token", { textLength: chunk.length });
        if (earlyPlayback) return;
        const segment = firstSpeakableSegment(streamed);
        if (!segment) return;
        spokenPrefix = segment;
        this.#log("first_speech_segment_ready", {
          textLength: segment.length,
        });
        this.#transition(ALWAYS_VOICE_STATES.SPEAKING);
        earlyPlayback = this.#speakSegment(prepareSpokenText(segment)).catch(
          (error) => {
            earlyError = error;
          },
        );
      });
      if (!answer) throw new Error("OMAI returned no response");
      this.lastResponse = answer;
      this.#log("chat_complete", { responseLength: answer.length });
      this.#emit();
      if (earlyPlayback) await earlyPlayback;
      if (earlyError) throw earlyError;
      if (this.playbackCancelled) return;
      const remainder = prepareSpokenText(
        spokenPrefix ? answer.slice(spokenPrefix.length).trim() : answer,
      );
      if (remainder) {
        this.#transition(ALWAYS_VOICE_STATES.SPEAKING);
        await this.#speakSegment(remainder);
      }
      this.#rearm(true);
    } catch (error) {
      this.#degrade(error);
      setTimeout(
        () => this.enabled && this.#rearm(this.conversationActive),
        1500,
      );
    } finally {
      this.finalizing = false;
    }
  }

  async #speakSegment(text) {
    this.#log("tts_request", { textLength: text.length });
    const form = new FormData();
    form.append("text", text);
    form.append("voice", "af_heart");
    form.append("speed", String(this.speakingSpeed));
    form.append("request_id", crypto.randomUUID());
    if (this.interactionId) form.append("interaction_id", this.interactionId);
    const response = await this.fetcher(
      `${API_BASE_URL}/api/v1/voice/synthesize`,
      { method: "POST", body: form },
    );
    if (!response.ok) throw new Error("Speech synthesis failed");
    const blob = await response.blob();
    if (!blob.size) throw new Error("Speech synthesis returned empty audio");
    this.#log("tts_complete", {
      audioBytes: blob.size,
      mimeType: blob.type || response.headers.get("content-type"),
    });
    await this.#playBlob(blob);
    this.#log("playback_complete");
  }

  async #playBlob(blob) {
    if (this.context?.decodeAudioData && this.context?.createBufferSource) {
      await this.context.resume();
      const decoded = await this.context.decodeAudioData(
        (await blob.arrayBuffer()).slice(0),
      );
      await new Promise((resolve, reject) => {
        const source = this.context.createBufferSource();
        this.playbackSource = source;
        source.buffer = decoded;
        source.connect(this.context.destination);
        source.onended = resolve;
        try {
          source.start();
          this.#log("playback_started", {
            durationSeconds: decoded.duration,
            sampleRate: decoded.sampleRate,
          });
        } catch (error) {
          reject(error);
        }
      });
      this.playbackSource?.disconnect();
      this.playbackSource = null;
      return;
    }
    const url = URL.createObjectURL(blob);
    this.audio = new Audio(url);
    await new Promise((resolve, reject) => {
      this.audio.addEventListener("ended", resolve, { once: true });
      this.audio.addEventListener("error", reject, { once: true });
      this.audio
        .play()
        .then(() => this.#log("playback_started"))
        .catch(() => reject(new Error("Browser blocked audio playback")));
    });
    URL.revokeObjectURL(url);
    this.audio = null;
  }

  #rearm(conversation = this.conversationActive) {
    if (!this.enabled) return;
    this.#transition(ALWAYS_VOICE_STATES.REARMING);
    this.frames = [];
    this.totalSamples = 0;
    this.wakeBuffer = new Float32Array(0);
    this.hasSpeech = false;
    this.silenceChecks = 0;
    this.captureStartedAt = 0;
    this.lastVadSampleCount = 0;
    setTimeout(() => {
      if (!this.enabled) return;
      this.lastError = "";
      if (conversation && this.conversationActive) {
        this.interactionId = crypto.randomUUID();
        this.interactionStartedAt = performance.now();
        this.captureStartedAt = Date.now();
        this.conversationDeadline =
          this.captureStartedAt + CONVERSATION_TIMEOUT_MS;
        this.#log("conversation_listening");
        this.#transition(ALWAYS_VOICE_STATES.CAPTURING);
      } else {
        this.conversationDeadline = 0;
        this.#transition(ALWAYS_VOICE_STATES.WAKE_LISTENING);
      }
    }, 500);
  }

  async #audioRequest(endpoint, samples, fields = {}) {
    const form = new FormData();
    form.append(
      "audio",
      new Blob([this.#wav(samples)], { type: "audio/wav" }),
      "audio.wav",
    );
    Object.entries(fields).forEach(([key, value]) => form.append(key, value));
    const response = await this.fetcher(
      `${API_BASE_URL}/api/v1/voice/${endpoint}`,
      { method: "POST", body: form },
    );
    if (!response.ok)
      throw new Error(`${endpoint} failed (${response.status})`);
    return response.json();
  }

  #mergeFrames() {
    const length = this.frames.reduce((count, item) => count + item.length, 0);
    const output = new Float32Array(length);
    let offset = 0;
    this.frames.forEach((frame) => {
      output.set(frame, offset);
      offset += frame.length;
    });
    return output;
  }

  #append(left, right, limit) {
    const output = new Float32Array(
      Math.min(limit, left.length + right.length),
    );
    const combined = new Float32Array(left.length + right.length);
    combined.set(left);
    combined.set(right, left.length);
    output.set(combined.slice(-limit));
    return output;
  }

  #resample(input, sourceRate) {
    if (sourceRate === SAMPLE_RATE) return new Float32Array(input);
    const output = new Float32Array(
      Math.round((input.length * SAMPLE_RATE) / sourceRate),
    );
    for (let index = 0; index < output.length; index += 1) {
      const position = (index * sourceRate) / SAMPLE_RATE;
      const before = Math.floor(position);
      const after = Math.min(before + 1, input.length - 1);
      output[index] =
        input[before] + (input[after] - input[before]) * (position - before);
    }
    return output;
  }

  #wav(samples) {
    const buffer = new ArrayBuffer(44 + samples.length * 2);
    const view = new DataView(buffer);
    const write = (offset, text) =>
      [...text].forEach((value, index) =>
        view.setUint8(offset + index, value.charCodeAt(0)),
      );
    write(0, "RIFF");
    view.setUint32(4, 36 + samples.length * 2, true);
    write(8, "WAVE");
    write(12, "fmt ");
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true);
    view.setUint16(22, 1, true);
    view.setUint32(24, SAMPLE_RATE, true);
    view.setUint32(28, SAMPLE_RATE * 2, true);
    view.setUint16(32, 2, true);
    view.setUint16(34, 16, true);
    write(36, "data");
    view.setUint32(40, samples.length * 2, true);
    samples.forEach((sample, index) =>
      view.setInt16(
        44 + index * 2,
        Math.max(-1, Math.min(1, sample)) * 32767,
        true,
      ),
    );
    return buffer;
  }

  #degrade(error) {
    this.lastError =
      error instanceof Error ? error.message : "Voice service unavailable";
    this.#transition(ALWAYS_VOICE_STATES.DEGRADED);
  }

  #transition(state) {
    this.state = state;
    this.#log("state_transition", { state });
    this.#emit();
  }

  #log(event, metadata = {}) {
    this.diagnostics.push({
      at: new Date().toISOString(),
      event,
      interactionId: this.interactionId,
      elapsedMs: this.interactionStartedAt
        ? Math.round(performance.now() - this.interactionStartedAt)
        : null,
      ...metadata,
    });
    if (this.diagnostics.length > 100) this.diagnostics.shift();
  }

  #emit() {
    this.dispatchEvent(
      new CustomEvent("statechange", { detail: this.snapshot() }),
    );
  }
}
