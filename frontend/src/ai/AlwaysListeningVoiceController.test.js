/* eslint-disable */
// @ts-nocheck
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  ALWAYS_VOICE_STATES,
  AlwaysListeningVoiceController,
} from "./AlwaysListeningVoiceController";

const track = { stop: vi.fn() };
const stream = { getTracks: () => [track] };
const processor = {
  connect: vi.fn(),
  disconnect: vi.fn(),
  onaudioprocess: null,
};
const source = { connect: vi.fn(), disconnect: vi.fn() };
const playbackSource = {
  connect: vi.fn(),
  disconnect: vi.fn(),
  stop: vi.fn(),
  onended: null,
  start: vi.fn(() => queueMicrotask(() => playbackSource.onended?.())),
};
const context = {
  sampleRate: 48_000,
  destination: {},
  resume: vi.fn(async () => {}),
  close: vi.fn(async () => {}),
  createMediaStreamSource: vi.fn(() => source),
  createScriptProcessor: vi.fn(() => processor),
  decodeAudioData: vi.fn(async () => ({ duration: 0.5, sampleRate: 24_000 })),
  createBufferSource: vi.fn(() => playbackSource),
};

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

describe("AlwaysListeningVoiceController", () => {
  it("acquires one shared stream, exposes wake listening, and releases tracks", async () => {
    vi.useFakeTimers();
    const getUserMedia = vi.fn(async () => stream);
    const controller = new AlwaysListeningVoiceController({
      submitChat: vi.fn(),
      mediaDevices: { getUserMedia },
      fetcher: vi.fn(async () => ({ ok: true })),
      audioContextFactory: () => context,
    });
    await controller.enable();
    await vi.advanceTimersByTimeAsync(600);
    expect(controller.snapshot().state).toBe(
      ALWAYS_VOICE_STATES.WAKE_LISTENING,
    );
    await controller.enable();
    expect(getUserMedia).toHaveBeenCalledTimes(1);
    controller.disable();
    expect(track.stop).toHaveBeenCalledOnce();
  });

  it("shows permission required without creating fake listening state", async () => {
    const error = new Error("denied");
    error.name = "NotAllowedError";
    const controller = new AlwaysListeningVoiceController({
      submitChat: vi.fn(),
      mediaDevices: {
        getUserMedia: vi.fn(async () => {
          throw error;
        }),
      },
      fetcher: vi.fn(),
      audioContextFactory: () => context,
    });
    await controller.enable();
    expect(controller.snapshot().state).toBe(
      ALWAYS_VOICE_STATES.PERMISSION_REQUIRED,
    );
  });

  it("keeps the global controller independent from Chat Drawer lifecycle", () => {
    const controller = new AlwaysListeningVoiceController({
      submitChat: vi.fn(),
      mediaDevices: { getUserMedia: vi.fn() },
      fetcher: vi.fn(),
      audioContextFactory: () => context,
    });
    expect(controller.snapshot().state).toBe(ALWAYS_VOICE_STATES.DISABLED);
    expect(controller).toBeInstanceOf(EventTarget);
  });

  it("runs 50 consecutive conversation-mode cycles without another wake phrase", async () => {
    vi.useFakeTimers();
    let vadSpeech = true;
    const submitChat = vi.fn(async (_text, onText) => {
      onText?.("Voice response is working.");
      return "Voice response is working.";
    });
    const fetcher = vi.fn(async (url) => {
      if (url.endsWith("/health")) return { ok: true };
      if (url.endsWith("/wake"))
        return { ok: true, json: async () => ({ detected: true, score: 0.9 }) };
      if (url.endsWith("/vad"))
        return {
          ok: true,
          json: async () => ({
            speech: vadSpeech,
            timestamps: vadSpeech ? [{ start: 0, end: 1 }] : [],
          }),
        };
      if (url.endsWith("/transcribe"))
        return {
          ok: true,
          json: async () => ({ transcript: "Tell me voice works." }),
        };
      if (url.endsWith("/synthesize"))
        return {
          ok: true,
          blob: async () =>
            new Blob([new Uint8Array([1, 2])], { type: "audio/wav" }),
          headers: new Headers({ "content-type": "audio/wav" }),
        };
      return { ok: true };
    });
    class FakeAudio extends EventTarget {
      constructor(src) {
        super();
        this.src = src;
        this.currentTime = 0;
      }
      pause() {}
      async play() {
        queueMicrotask(() => this.dispatchEvent(new Event("ended")));
      }
    }
    vi.stubGlobal("Audio", FakeAudio);
    vi.stubGlobal("crypto", {
      randomUUID: vi.fn(() => `voice-${submitChat.mock.calls.length}`),
    });
    vi.stubGlobal("URL", {
      createObjectURL: vi.fn(() => "blob:voice"),
      revokeObjectURL: vi.fn(),
    });
    const controller = new AlwaysListeningVoiceController({
      submitChat,
      mediaDevices: { getUserMedia: vi.fn(async () => stream) },
      fetcher,
      audioContextFactory: () => context,
    });
    await controller.enable();
    await vi.advanceTimersByTimeAsync(600);
    const feed = async () => {
      processor.onaudioprocess({
        inputBuffer: { getChannelData: () => new Float32Array(4096).fill(0.2) },
      });
      await vi.advanceTimersByTimeAsync(0);
    };
    for (let index = 0; index < 31; index += 1) await feed();
    expect(controller.snapshot().error).toBe("");
    expect(controller.snapshot().state).toBe(ALWAYS_VOICE_STATES.CAPTURING);
    for (let cycle = 0; cycle < 50; cycle += 1) {
      const frameCount = cycle === 0 ? 6 : 12;
      for (let index = 0; index < frameCount; index += 1) await feed();
      await vi.advanceTimersByTimeAsync(600);
      expect(controller.snapshot().state).toBe(ALWAYS_VOICE_STATES.CAPTURING);
      expect(submitChat).toHaveBeenCalledTimes(cycle + 1);
    }
    expect(submitChat).toHaveBeenCalledWith(
      "Tell me voice works.",
      expect.any(Function),
    );
    expect(controller.snapshot().response).toBe("Voice response is working.");
    expect(controller.snapshot().state).toBe(ALWAYS_VOICE_STATES.CAPTURING);
    vadSpeech = false;
    for (let index = 0; index < 85; index += 1) {
      await feed();
      await vi.advanceTimersByTimeAsync(250);
    }
    await vi.advanceTimersByTimeAsync(600);
    expect(controller.snapshot().state).toBe(
      ALWAYS_VOICE_STATES.WAKE_LISTENING,
    );
    controller.disable();
  });
});
