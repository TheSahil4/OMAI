/** Observable Firebase authentication and local claim-structure guard. */

import { getIdTokenResult, onIdTokenChanged } from "firebase/auth";

export const SECURITY_STATES = Object.freeze({
  INITIALIZING: "INITIALIZING",
  VERIFYING: "VERIFYING",
  AUTHENTICATED: "AUTHENTICATED",
  PUBLIC: "PUBLIC",
  ERROR: "ERROR",
});

/** @typedef {Readonly<{state: string, user: unknown, claims: Readonly<Record<string, unknown>> | null, error: unknown}>} SecuritySnapshot */

export class SecurityGuard {
  /** @param {import("firebase/auth").Auth} auth @param {{projectId: string, clockSkewSeconds?: number}} options */
  constructor(auth, { projectId, clockSkewSeconds = 60 }) {
    if (!projectId) throw new TypeError("Firebase projectId is required");
    this.auth = auth;
    this.projectId = projectId;
    this.clockSkewSeconds = clockSkewSeconds;
    /** @type {Set<(snapshot: Readonly<Record<string, unknown>>) => void>} */
    this.listeners = new Set();
    /** @type {SecuritySnapshot} */
    this.snapshot = Object.freeze({
      state: SECURITY_STATES.INITIALIZING,
      user: null,
      claims: null,
      error: null,
    });
    /** @type {undefined | (() => void)} */
    this.stopObserving = undefined;
  }

  start() {
    if (this.stopObserving) return this.stopObserving;
    this.stopObserving = onIdTokenChanged(
      this.auth,
      (user) => void this.#handleUser(user),
      (error) =>
        this.#publish({
          state: SECURITY_STATES.ERROR,
          user: null,
          claims: null,
          error,
        }),
    );
    return () => this.stop();
  }

  stop() {
    this.stopObserving?.();
    this.stopObserving = undefined;
  }

  /** @param {(snapshot: Readonly<Record<string, unknown>>) => void} listener */
  subscribe(listener) {
    this.listeners.add(listener);
    queueMicrotask(() => listener(this.snapshot));
    return () => this.listeners.delete(listener);
  }

  /** @param {import("firebase/auth").User | null} user */
  async #handleUser(user) {
    if (user === null) {
      this.#publish({
        state: SECURITY_STATES.PUBLIC,
        user: null,
        claims: null,
        error: null,
      });
      return;
    }
    this.#publish({
      state: SECURITY_STATES.VERIFYING,
      user,
      claims: null,
      error: null,
    });
    try {
      const tokenResult = await getIdTokenResult(user, false);
      const claims = verifyClaimsStructure(tokenResult.claims, {
        projectId: this.projectId,
        clockSkewSeconds: this.clockSkewSeconds,
      });
      this.#publish({
        state: SECURITY_STATES.AUTHENTICATED,
        user,
        claims,
        error: null,
      });
    } catch (error) {
      this.#publish({
        state: SECURITY_STATES.ERROR,
        user: null,
        claims: null,
        error,
      });
    }
  }

  /** @param {SecuritySnapshot} snapshot */
  #publish(snapshot) {
    this.snapshot = Object.freeze(snapshot);
    for (const listener of this.listeners) listener(this.snapshot);
  }
}

/** @param {Record<string, unknown>} claims @param {{projectId: string, clockSkewSeconds?: number, nowSeconds?: number}} options */
export function verifyClaimsStructure(
  claims,
  { projectId, clockSkewSeconds = 60, nowSeconds = Date.now() / 1000 },
) {
  if (
    ["iss", "aud", "sub"].some(
      (name) => typeof claims[name] !== "string" || claims[name] === "",
    )
  ) {
    throw new TypeError("JWT is missing required string claims");
  }
  const issuedAt = claims.iat;
  const expiresAt = claims.exp;
  const authenticatedAt = claims.auth_time;
  if (
    typeof issuedAt !== "number" ||
    !Number.isFinite(issuedAt) ||
    typeof expiresAt !== "number" ||
    !Number.isFinite(expiresAt) ||
    typeof authenticatedAt !== "number" ||
    !Number.isFinite(authenticatedAt)
  ) {
    throw new TypeError("JWT is missing required numeric claims");
  }
  if (
    claims.aud !== projectId ||
    claims.iss !== `https://securetoken.google.com/${projectId}`
  ) {
    throw new Error("JWT audience or issuer is invalid");
  }
  if (
    expiresAt <= nowSeconds - clockSkewSeconds ||
    issuedAt > nowSeconds + clockSkewSeconds
  ) {
    throw new Error("JWT is expired or issued in the future");
  }
  return Object.freeze({ ...claims });
}
