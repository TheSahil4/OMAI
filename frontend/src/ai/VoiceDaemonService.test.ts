import { afterEach, describe, expect, it, vi } from "vitest";

import {
  VOICE_DAEMON_EVENT_TYPES,
  VoiceDaemonService,
  normalizeVoiceDaemonStatus,
} from "./VoiceDaemonService";

afterEach(() => vi.useRealTimers());

describe("VoiceDaemonService contract", () => {
  it("preserves numeric PortAudio device identifiers", () => {
    const snapshot = normalizeVoiceDaemonStatus({
      state: "LISTENING",
      input_devices: [{ id: 7, name: "USB microphone" }],
      output_devices: [{ id: 11, name: "USB speaker" }],
      selected_input_device: 7,
      selected_output_device: 11,
    });
    expect(snapshot.inputDevices[0]?.id).toBe(7);
    expect(snapshot.outputDevices[0]?.id).toBe(11);
    expect(snapshot.selectedInputDevice).toBe(7);
    expect(snapshot.selectedOutputDevice).toBe(11);
  });

  it("assembles streamed display chunks once and clears interrupted output", () => {
    const first = normalizeVoiceDaemonStatus({
      type: "display_chunk",
      state: "GENERATING",
      payload: { text: "Hello " },
    });
    const second = normalizeVoiceDaemonStatus(
      {
        type: "display_chunk",
        state: "GENERATING",
        payload: { text: "world." },
      },
      first,
    );
    const interrupted = normalizeVoiceDaemonStatus(
      { type: "interrupted", state: "INTERRUPTED" },
      second,
    );
    expect(second.assistantResponse).toBe("Hello world.");
    expect(interrupted.assistantResponse).toBe("");
  });

  it("subscribes to every required Stage 14 event", () => {
    expect(VOICE_DAEMON_EVENT_TYPES).toEqual(
      expect.arrayContaining([
        "state_changed",
        "wake_detected",
        "speech_started",
        "partial_transcript",
        "final_transcript",
        "thinking",
        "display_chunk",
        "assistant_final",
        "tts_started",
        "playback_started",
        "playback_completed",
        "interrupted",
        "recoverable_error",
        "fatal_error",
        "device_changed",
        "worker_health_changed",
      ]),
    );
  });

  it("distinguishes a reachable backend from an unavailable voice daemon", async () => {
    const service = new VoiceDaemonService({
      fetcher: vi.fn(() =>
        Promise.resolve(new Response("unavailable", { status: 503 })),
      ),
    });
    const status = await service.refresh();
    expect(status.connected).toBe(true);
    expect(status.daemon).toBe("UNAVAILABLE");
    expect(status.recovery).toBe("VOICE_UNAVAILABLE");
  });

  it("reconnects SSE once after a recoverable disconnect", async () => {
    vi.useFakeTimers();
    class FakeEventSource extends EventTarget {
      onmessage: ((event: MessageEvent<string>) => void) | null = null;
      onerror: ((event: Event) => void) | null = null;
      close = vi.fn();
    }
    const sources: FakeEventSource[] = [];
    const fetcher = vi.fn((input: RequestInfo | URL) => {
      const url =
        typeof input === "string"
          ? input
          : input instanceof URL
            ? input.href
            : input.url;
      const payload = url.endsWith("/devices")
        ? { input_devices: [], output_devices: [] }
        : {
            daemon: "READY",
            state: "ALWAYS_ON_WAKE_MODE",
            worker_health: { stt: "READY", tts: "READY", vad: "READY" },
          };
      return Promise.resolve(
        new Response(JSON.stringify(payload), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      );
    });
    const service = new VoiceDaemonService({
      fetcher,
      pollIntervalMs: 10_000,
      eventSourceFactory: () => {
        const source = new FakeEventSource();
        sources.push(source);
        return source as unknown as EventSource;
      },
    });

    await service.start();
    expect(sources).toHaveLength(1);
    sources[0]?.onerror?.(new Event("error"));
    await vi.advanceTimersByTimeAsync(500);
    expect(sources).toHaveLength(2);
    service.stop();
  });
});
