// @ts-nocheck -- public contracts are declared in types.ts; runtime adapters are intentionally injectable.
import { requestAI } from "../api";

export const VOICE_STATES = Object.freeze({
  PERMISSION_PENDING: "PERMISSION_PENDING",
  PERMISSION_GRANTED: "PERMISSION_GRANTED",
  PERMISSION_DENIED: "PERMISSION_DENIED",
  SERVICE_LOADING: "SERVICE_LOADING",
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
      ((payload, signal) =>
        requestAI("/voice/transcribe", {
          method: "POST",
          body: payload,
          signal,
        }));
    this.ttsAdapter =
      ttsAdapter ??
      ((payload, signal) =>
        requestAI("/voice/synthesize", {
          method: "POST",
          body: payload,
          signal,
        }));
    this.state = VOICE_STATES.SERVICE_LOADING;
    this.stream = null;
    this.recorder = null;
    this.chunks = [];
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
    return { status: "LISTENING" };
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
      const bytes = new Uint8Array(await audioInput.arrayBuffer());
      let binary = "";
      for (const byte of bytes) binary += String.fromCharCode(byte);
      const result = await this.sttAdapter(
        {
          request_id: crypto.randomUUID(),
          audio_base64: btoa(binary),
          content_type: audioInput.type || "audio/webm",
        },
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
      return await this.ttsAdapter(
        { request_id: crypto.randomUUID(), text, ...options },
        options.signal,
      );
    } catch (error) {
      this.systemLog.failure("tts_service_unavailable", error, {
        capability: "voice",
      });
      return { status: "DEGRADED", audio: null };
    }
  }

  getStatus() {
    return { state: this.state, enabled: this.state !== VOICE_STATES.DISABLED };
  }
  dispose() {
    if (this.recorder?.state === "recording") this.recorder.stop();
    this.stream?.getTracks().forEach((track) => track.stop());
    this.stream = null;
  }
  #state(state) {
    this.state = state;
    this.dispatchEvent(
      new CustomEvent("voiceStateChanged", { detail: { state } }),
    );
  }
}
