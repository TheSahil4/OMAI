// @ts-nocheck -- public contracts are declared in types.ts; runtime adapters are intentionally injectable.
import { API_BASE_URL } from "../api";

export const VOICE_STATES = Object.freeze({
  PERMISSION_PENDING: "PERMISSION_PENDING",
  PERMISSION_GRANTED: "PERMISSION_GRANTED",
  PERMISSION_DENIED: "PERMISSION_DENIED",
  SERVICE_LOADING: "SERVICE_LOADING",
  IDLE: "IDLE",
  CAPTURING: "CAPTURING",
  TRANSCRIBING: "TRANSCRIBING",
  THINKING: "THINKING",
  SPEAKING: "SPEAKING",
  INTERRUPTED: "INTERRUPTED",
  READY: "READY",
  DEGRADED: "DEGRADED",
  ERROR: "ERROR",
  DISABLED: "DISABLED",
});

export class VoiceService extends EventTarget {
  /** @param {{systemLog: import("./SystemLog").SystemLog, sttAdapter?: Function, ttsAdapter?: Function, mediaDevices?: MediaDevices}} options */
  constructor({
    systemLog,
    sttAdapter = null,
    ttsAdapter = null,
    mediaDevices = navigator.mediaDevices,
  }) {
    super();
    this.systemLog = systemLog;
    this.mediaDevices = mediaDevices;
    this.sttAdapter =
      sttAdapter ??
      (async (payload, signal) => {
        const form = new FormData();
        form.append("audio", payload.audio, "utterance.webm");
        form.append("language", payload.language ?? "auto");
        const response = await fetch(
          `${API_BASE_URL}/api/v1/voice/transcribe`,
          { method: "POST", body: form, signal },
        );
        if (!response.ok)
          throw new Error(`STT failed with status ${response.status}`);
        return response.json();
      });
    this.ttsAdapter =
      ttsAdapter ??
      (async (payload, signal) => {
        const form = new FormData();
        form.append("text", payload.text);
        if (payload.voice) form.append("voice", payload.voice);
        const response = await fetch(
          `${API_BASE_URL}/api/v1/voice/synthesize`,
          { method: "POST", body: form, signal },
        );
        if (!response.ok)
          throw new Error(`TTS failed with status ${response.status}`);
        return response.blob();
      });
    this.state = VOICE_STATES.SERVICE_LOADING;
    this.stream = null;
    this.recorder = null;
    this.chunks = [];
    this.audio = null;
  }

  async requestMicAccess() {
    this.#state(VOICE_STATES.PERMISSION_PENDING);
    try {
      this.stream = await this.mediaDevices.getUserMedia({ audio: true });
      this.#state(VOICE_STATES.PERMISSION_GRANTED);
      return true;
    } catch (error) {
      this.#state(VOICE_STATES.PERMISSION_DENIED);
      this.#state(VOICE_STATES.DISABLED);
      this.systemLog.failure("microphone_permission_denied", error, {
        capability: "voice",
      });
      return false;
    }
  }

  async startListening() {
    if (!this.stream && !(await this.requestMicAccess()))
      return { status: VOICE_STATES.DISABLED };
    this.chunks = [];
    this.recorder = new MediaRecorder(this.stream);
    this.recorder.addEventListener("dataavailable", (event) => {
      if (event.data.size > 0) this.chunks.push(event.data);
    });
    this.recorder.start();
    this.#state(VOICE_STATES.CAPTURING);
    return { status: VOICE_STATES.CAPTURING };
  }

  stopListening() {
    if (!this.recorder) return Promise.resolve(null);
    return new Promise((resolve) => {
      this.recorder?.addEventListener(
        "stop",
        () => resolve(new Blob(this.chunks, { type: this.recorder?.mimeType })),
        { once: true },
      );
      this.recorder?.stop();
    });
  }

  async transcribe(audioInput, { signal } = {}) {
    this.#state(VOICE_STATES.SERVICE_LOADING);
    try {
      this.#state(VOICE_STATES.TRANSCRIBING);
      const result = await this.sttAdapter(
        { audio: audioInput, language: "auto" },
        signal,
      );
      this.#state(VOICE_STATES.READY);
      return result;
    } catch (error) {
      this.#state(VOICE_STATES.DEGRADED);
      this.systemLog.failure("stt_service_unavailable", error, {
        capability: "voice",
      });
      return { status: "DEGRADED", transcript: null };
    }
  }

  async synthesize(text, options = {}) {
    try {
      this.#state(VOICE_STATES.SPEAKING);
      const blob = await this.ttsAdapter({ text, ...options }, options.signal);
      this.audio = new Audio(URL.createObjectURL(blob));
      this.audio.addEventListener(
        "ended",
        () => this.#state(VOICE_STATES.IDLE),
        { once: true },
      );
      await this.audio.play();
      return { status: VOICE_STATES.SPEAKING, audio: blob };
    } catch (error) {
      this.systemLog.failure("tts_service_unavailable", error, {
        capability: "voice",
      });
      return { status: "DEGRADED", audio: null };
    }
  }
  stopSpeaking() {
    if (!this.audio) return false;
    this.audio.pause();
    this.audio.currentTime = 0;
    this.audio = null;
    this.#state(VOICE_STATES.INTERRUPTED);
    void fetch(`${API_BASE_URL}/api/v1/voice/cancel`, { method: "POST" });
    return true;
  }

  getStatus() {
    return { state: this.state, enabled: this.state !== VOICE_STATES.DISABLED };
  }
  dispose() {
    if (this.recorder?.state === "recording") this.recorder.stop();
    this.stream?.getTracks().forEach((track) => track.stop());
    this.stream = null;
    this.stopSpeaking();
  }
  #state(state) {
    this.state = state;
    this.dispatchEvent(
      new CustomEvent("voiceStateChanged", { detail: { state } }),
    );
  }
}
