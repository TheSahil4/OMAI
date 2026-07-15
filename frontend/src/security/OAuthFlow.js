/** Non-blocking Firebase Google OAuth flow with permission fallback events. */

import { GoogleAuthProvider, signInWithPopup } from "firebase/auth";

export const AUTH_PERMISSION_REQUIRED = "AUTH_PERMISSION_REQUIRED";
const PERMISSION_ERROR_CODES = new Set([
  "auth/popup-blocked",
  "auth/popup-closed-by-user",
  "auth/cancelled-popup-request",
  "auth/operation-not-supported-in-this-environment",
]);

export class OAuthFlow {
  /** @param {import("firebase/auth").Auth} auth @param {{eventTarget?: EventTarget, popupSignIn?: typeof signInWithPopup}} options */
  constructor(
    auth,
    { eventTarget = globalThis, popupSignIn = signInWithPopup } = {},
  ) {
    this.auth = auth;
    this.eventTarget = eventTarget;
    this.popupSignIn = popupSignIn;
    this.provider = new GoogleAuthProvider();
    this.provider.setCustomParameters({ prompt: "select_account" });
    /** @type {Array<Readonly<{provider: "google", requestedAt: string}>>} */
    this.pendingRequests = [];
  }

  async signInWithGoogle() {
    try {
      const result = await Promise.resolve().then(() =>
        this.popupSignIn(this.auth, this.provider),
      );
      return {
        state: "AUTHENTICATED",
        user: result.user,
        credential: GoogleAuthProvider.credentialFromResult(result),
      };
    } catch (error) {
      const code =
        typeof error === "object" && error !== null && "code" in error
          ? error.code
          : undefined;
      if (!PERMISSION_ERROR_CODES.has(String(code))) throw error;
      const request = Object.freeze({
        provider: /** @type {const} */ ("google"),
        requestedAt: new Date().toISOString(),
      });
      this.pendingRequests.push(request);
      const event = new CustomEvent(AUTH_PERMISSION_REQUIRED, {
        detail: { code, request },
      });
      this.eventTarget.dispatchEvent(event);
      return { state: AUTH_PERMISSION_REQUIRED, event, request };
    }
  }
}
