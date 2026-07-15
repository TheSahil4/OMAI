import { describe, expect, it, vi } from "vitest";

import {
  decryptData,
  encryptData,
  PENDING_STORAGE_ACCESS,
} from "./StorageManager";

describe("StorageManager", () => {
  it("round-trips authenticated JSON with an AES-256 key", async () => {
    const key = crypto.getRandomValues(new Uint8Array(32));
    const encrypted = await encryptData({ token: "secret" }, key);
    expect(encrypted).not.toBe(PENDING_STORAGE_ACCESS);
    if ("state" in encrypted)
      throw new Error("Web Crypto unexpectedly unavailable");
    await expect(decryptData(encrypted, key)).resolves.toEqual({
      token: "secret",
    });
  });

  it("returns pending state when Web Crypto is unavailable", async () => {
    vi.stubGlobal("crypto", undefined);
    await expect(
      encryptData({ public: true }, new Uint8Array(32)),
    ).resolves.toBe(PENDING_STORAGE_ACCESS);
    vi.unstubAllGlobals();
  });

  it("rejects keys that are not 256 bits", async () => {
    await expect(encryptData("secret", new Uint8Array(16))).rejects.toThrow(
      "32 bytes",
    );
  });
});
