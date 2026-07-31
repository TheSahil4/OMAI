import { afterEach, describe, expect, it, vi } from "vitest";

import {
  AIRequestError,
  requestAIStream,
  watchBackendHealth,
  type BackendConnectionState,
} from "./api";

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("requestAIStream", () => {
  it("preserves a normalized error thrown by the chunk consumer", async () => {
    const body = `${JSON.stringify({ sequence: 0, error: { code: "MODEL_LOAD_FAILED" } })}\n`;
    vi.stubGlobal(
      "fetch",
      vi.fn(() => Promise.resolve(new Response(body, { status: 200 }))),
    );
    const expected = new Error("normalized backend error");
    await expect(
      requestAIStream("/stream", {}, () => {
        throw expected;
      }),
    ).rejects.toBe(expected);
  });

  it("maps a genuine reader failure to STREAM_INTERRUPTED", async () => {
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.error(new Error("connection dropped"));
      },
    });
    vi.stubGlobal(
      "fetch",
      vi.fn(() => Promise.resolve(new Response(body, { status: 200 }))),
    );
    await expect(
      requestAIStream("/stream", {}, () => undefined),
    ).rejects.toEqual(
      expect.objectContaining<Partial<AIRequestError>>({
        code: "STREAM_INTERRUPTED",
      }),
    );
  });
});

describe("watchBackendHealth", () => {
  it("treats bounded startup failures as starting and recovers automatically", async () => {
    vi.useFakeTimers();
    const states: BackendConnectionState[] = [];
    const fetchHealth = vi
      .fn<() => Promise<{ status: "ok" }>>()
      .mockRejectedValueOnce(new Error("starting"))
      .mockRejectedValueOnce(new Error("starting"))
      .mockResolvedValue({ status: "ok" });

    const stop = watchBackendHealth((state) => states.push(state), {
      fetchHealth,
      onlineIntervalMs: 10_000,
    });
    await vi.advanceTimersByTimeAsync(0);
    await vi.advanceTimersByTimeAsync(1_000);
    await vi.advanceTimersByTimeAsync(2_000);

    expect(states).toEqual([
      "checking",
      "starting",
      "starting",
      "connected",
    ]);
    stop();
  });

  it("stops retry timers cleanly", async () => {
    vi.useFakeTimers();
    const fetchHealth = vi
      .fn<() => Promise<{ status: "ok" }>>()
      .mockRejectedValue(new Error("offline"));
    const stop = watchBackendHealth(() => undefined, { fetchHealth });
    await vi.advanceTimersByTimeAsync(0);
    stop();
    const calls = fetchHealth.mock.calls.length;
    await vi.advanceTimersByTimeAsync(30_000);
    expect(fetchHealth).toHaveBeenCalledTimes(calls);
  });
});
