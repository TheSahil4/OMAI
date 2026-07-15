import { describe, expect, it } from "vitest";

import { createIsolationGate, SANDBOX_UNAVAILABLE } from "./IsolationGate";

const unavailableWorker = () => {
  throw new Error("blocked");
};

describe("IsolationGate fallback", () => {
  it("uses a safe read-only simulation when workers are unavailable", async () => {
    const gate = createIsolationGate({ workerFactory: unavailableWorker });
    if (!("state" in gate)) throw new Error("Expected sandbox fallback");
    expect(gate.state).toBe(SANDBOX_UNAVAILABLE);
    await expect(
      gate.safeExecute({ operation: "inspect", input: { value: 1 } }),
    ).resolves.toMatchObject({
      mode: "read-only-simulation",
      readOnly: true,
    });
  });

  it("refuses terminal or script execution", async () => {
    const gate = createIsolationGate({ workerFactory: unavailableWorker });
    if (!("state" in gate)) throw new Error("Expected sandbox fallback");
    await expect(
      gate.safeExecute({ operation: "shell", input: "rm -rf /" }),
    ).rejects.toThrow("allowlisted");
  });
});
