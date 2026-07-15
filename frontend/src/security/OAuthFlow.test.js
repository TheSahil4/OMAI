import { describe, expect, it, vi } from "vitest";

import { AUTH_PERMISSION_REQUIRED, OAuthFlow } from "./OAuthFlow";

describe("OAuthFlow", () => {
  it("emits a recoverable event when popup permission is unavailable", async () => {
    const target = new EventTarget();
    const listener = vi.fn();
    target.addEventListener(AUTH_PERMISSION_REQUIRED, listener);
    const auth = /** @type {import("firebase/auth").Auth} */ (
      /** @type {unknown} */ ({})
    );
    const flow = new OAuthFlow(auth, {
      eventTarget: target,
      popupSignIn: vi.fn().mockRejectedValue({ code: "auth/popup-blocked" }),
    });
    await expect(flow.signInWithGoogle()).resolves.toMatchObject({
      state: AUTH_PERMISSION_REQUIRED,
    });
    expect(listener).toHaveBeenCalledOnce();
    expect(flow.pendingRequests).toHaveLength(1);
  });
});
