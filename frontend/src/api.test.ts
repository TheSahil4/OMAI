import { afterEach, describe, expect, it, vi } from "vitest";

import { AIRequestError, requestAIStream } from "./api";

afterEach(() => vi.unstubAllGlobals());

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
