// @ts-nocheck
import { describe, expect, it, vi } from "vitest";
import { SystemLog } from "./SystemLog";
import { VoiceService, VOICE_STATES } from "./VoiceService";

describe("VoiceService fallbacks", () => {
  it("emits pending before microphone permission resolves", async () => {
    let resolve;
    const mediaDevices = {
      getUserMedia: vi.fn(
        () =>
          new Promise((done) => {
            resolve = done;
          }),
      ),
    };
    const service = new VoiceService({
      systemLog: new SystemLog(),
      mediaDevices,
    });
    const states = [];
    service.addEventListener("voiceStateChanged", (event) =>
      states.push(event.detail.state),
    );
    const access = service.requestMicAccess();
    expect(states).toEqual([VOICE_STATES.PERMISSION_PENDING]);
    resolve({ getTracks: () => [] });
    await expect(access).resolves.toBe(true);
    expect(service.getStatus().state).toBe(VOICE_STATES.PERMISSION_GRANTED);
  });

  it("disables voice without blocking other modules when permission is denied", async () => {
    const sink = { log: vi.fn() };
    const service = new VoiceService({
      systemLog: new SystemLog(sink),
      mediaDevices: {
        getUserMedia: vi
          .fn()
          .mockRejectedValue(new DOMException("denied", "NotAllowedError")),
      },
    });
    await expect(service.requestMicAccess()).resolves.toBe(false);
    expect(service.getStatus()).toEqual({
      state: VOICE_STATES.DISABLED,
      enabled: false,
    });
    expect(sink.log).toHaveBeenCalledWith(
      "microphone_permission_denied",
      expect.anything(),
      "error",
    );
  });

  it("degrades while text interaction remains available when STT is offline", async () => {
    const service = new VoiceService({
      systemLog: new SystemLog(),
      mediaDevices: {},
      sttAdapter: vi.fn().mockRejectedValue(new Error("offline")),
    });
    await expect(
      service.transcribe(new Blob(["audio"], { type: "audio/webm" })),
    ).resolves.toEqual({ status: "DEGRADED", transcript: null });
    expect(service.getStatus().state).toBe(VOICE_STATES.DEGRADED);
  });
});
