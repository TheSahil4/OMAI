import { describe, expect, it } from "vitest";

import { normalizeVoiceDaemonStatus } from "../ai/VoiceDaemonService";
import { getVoicePresentation } from "./VoicePresentation";

describe("getVoicePresentation", () => {
  it.each([
    ["DISABLED", "idle", "Start Assistant"],
    ["ALWAYS_ON_WAKE_MODE", "idle", "Start Listening"],
    ["LISTENING", "listening", "Stop Assistant"],
    ["TRANSCRIBING", "processing", "Stop Assistant"],
    ["ROUTING", "processing", "Stop Assistant"],
    ["GENERATING", "processing", "Stop Assistant"],
    ["SPEAKING", "speaking", "Stop Speaking"],
    ["INTERRUPTED", "interrupted", "Start Listening"],
  ] as const)("maps %s to %s with %s", (state, orb, label) => {
    const status = normalizeVoiceDaemonStatus({
      connected: true,
      daemon: "READY",
      state,
      worker_health: { stt: "READY", tts: "READY", vad: "READY" },
    });
    const presentation = getVoicePresentation(status);
    expect(presentation.orb).toBe(orb);
    expect(presentation.action.label).toBe(label);
  });
});
