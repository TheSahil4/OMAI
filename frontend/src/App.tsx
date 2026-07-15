import { useEffect, useState } from "react";

import { fetchLiveness } from "./api";
import { OAuthFlow } from "./security/OAuthFlow";
import { SECURITY_STATES, SecurityGuard } from "./security/SecurityGuard";
import { firebaseAuth, firebaseConfigured, firebaseProjectId } from "./security/firebase";

type ConnectionState = "checking" | "connected" | "unavailable";

export function App() {
  const [connection, setConnection] = useState<ConnectionState>("checking");
  const [securityState, setSecurityState] = useState<string>(
    firebaseConfigured ? SECURITY_STATES.INITIALIZING : SECURITY_STATES.PUBLIC,
  );
  const [authNotice, setAuthNotice] = useState("");
  const secureStorageReady = globalThis.crypto?.subtle !== undefined;

  useEffect(() => {
    const controller = new AbortController();
    void fetchLiveness(controller.signal)
      .then(() => setConnection("connected"))
      .catch(() => setConnection("unavailable"));
    return () => controller.abort();
  }, []);

  useEffect(() => {
    if (firebaseAuth === null || typeof firebaseProjectId !== "string") return;
    const auth = firebaseAuth;
    const projectId = firebaseProjectId;
    const guard = new SecurityGuard(auth, { projectId });
    const unsubscribe = guard.subscribe((snapshot) => {
      if (typeof snapshot.state === "string") setSecurityState(snapshot.state);
    });
    guard.start();
    return () => {
      unsubscribe();
      guard.stop();
    };
  }, []);

  const signIn = () => {
    if (firebaseAuth === null) return;
    setAuthNotice("Opening secure sign-in…");
    const flow = new OAuthFlow(firebaseAuth);
    void flow.signInWithGoogle()
      .then((result) => {
        setAuthNotice(
          result.state === "AUTH_PERMISSION_REQUIRED"
            ? "Browser permission is required to continue sign-in."
            : "Sign-in completed.",
        );
      })
      .catch(() => setAuthNotice("Sign-in failed. Public mode remains available."));
  };

  const verifying = securityState === SECURITY_STATES.INITIALIZING || securityState === SECURITY_STATES.VERIFYING;

  return (
    <main className="shell">
      <section className="hero" aria-labelledby="page-title">
        <p className="eyebrow">OMAI CONTROL PLANE</p>
        <h1 id="page-title">Agent orchestration starts here.</h1>
        <p className="summary">
          The Stage 3 shell is connected to the FastAPI control plane and ready for task, agent, and terminal workflows.
        </p>
        <div className={`status status--${connection}`} role="status" aria-live="polite">
          <span className="status__dot" aria-hidden="true" />
          Backend: {connection}
        </div>
        <div className="security-grid">
          <section className="security-card" aria-live="polite">
            <span className="security-card__label">Secure storage</span>
            <strong>{secureStorageReady ? "AES-256 ready" : "Secure Storage Initializing"}</strong>
          </section>
          <section className="security-card" aria-busy={verifying} aria-live="polite">
            <span className="security-card__label">Identity guard</span>
            {verifying ? <span className="skeleton">Verifying session…</span> : <strong>{securityState}</strong>}
          </section>
        </div>
        {firebaseConfigured && securityState === SECURITY_STATES.PUBLIC ? (
          <button className="auth-button" type="button" onClick={signIn}>Continue with Google</button>
        ) : null}
        {!firebaseConfigured ? <p className="public-note">Firebase is not configured; public mode is active.</p> : null}
        {authNotice ? <p className="public-note" role="status">{authNotice}</p> : null}
      </section>
    </main>
  );
}
