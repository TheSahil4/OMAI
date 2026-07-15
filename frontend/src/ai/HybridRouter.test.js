// @ts-nocheck
import { describe, expect, it, vi } from "vitest";
import { HybridRouter } from "./HybridRouter";
import { SystemLog } from "./SystemLog";

const ready = { service_status: "READY", can_accept: true, queue_depth: 0 };
const unavailable = { service_status: "UNAVAILABLE", can_accept: false };
const router = (
  local,
  cloud,
  invoke = vi.fn().mockResolvedValue({ output: "ok" }),
) =>
  new HybridRouter({
    systemLog: new SystemLog(),
    health: vi.fn((provider) =>
      Promise.resolve(provider === "local" ? local : cloud),
    ),
    invoke,
    timeoutMs: 20,
  });

describe("HybridRouter capacity routing", () => {
  it("routes immediately to cloud when local inference is unavailable", async () => {
    expect(
      (await router(unavailable, ready).evaluateRoute({ prompt: "code" }))
        .provider,
    ).toBe("cloud");
  });
  it("routes the first request locally when the service can lazily activate its model", async () => {
    const result = await router(
      {
        service_status: "DEGRADED",
        service_ready: true,
        inference_ready: false,
        can_accept: false,
        queue_depth: 0,
      },
      unavailable,
    ).evaluateRoute({ prompt: "code" });
    expect(result).toMatchObject({
      provider: "local",
      reason: "LOCAL_MODEL_ACTIVATION_REQUIRED",
    });
  });
  it("routes around a local queue/resource threshold", async () => {
    expect(
      (
        await router({ ...ready, queue_depth: 99 }, ready).evaluateRoute({
          prompt: "code",
        })
      ).reason,
    ).toBe("LOCAL_CAPACITY_UNAVAILABLE");
  });
  it("returns degraded when cloud and local services are unavailable", async () => {
    expect(
      await router(unavailable, unavailable).dispatch({
        requestId: "r1",
        prompt: "task",
        idempotent: true,
      }),
    ).toMatchObject({ status: "DEGRADED_SERVICE", retryable: true });
  });
  it("honors unavailable cloud when local-only capacity also fails", async () => {
    expect(
      (
        await router(
          { ...ready, estimated_vram_pressure: 0.99 },
          unavailable,
        ).evaluateRoute({ prompt: "task" })
      ).provider,
    ).toBeNull();
  });
  it("cancels once without duplicate side-effect execution", async () => {
    const invoke = vi.fn(
      (_provider, _body, signal) =>
        new Promise((_resolve, reject) =>
          signal.addEventListener("abort", () =>
            reject(new DOMException("cancelled", "AbortError")),
          ),
        ),
    );
    const controller = new AbortController();
    const result = router(ready, ready, invoke).dispatch(
      { requestId: "side-effect", prompt: "run", idempotent: false },
      { signal: controller.signal },
    );
    await vi.waitFor(() => expect(invoke).toHaveBeenCalledOnce());
    controller.abort();
    expect(await result).toMatchObject({
      status: "CANCELLED",
      retryable: false,
    });
    expect(invoke).toHaveBeenCalledOnce();
  });
});
