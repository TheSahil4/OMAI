import { useEffect, useRef, useState } from "react";

import { fetchLiveness, requestAI } from "./api";
import { SystemLog } from "./ai/SystemLog";
import { VoiceService, VOICE_STATES } from "./ai/VoiceService";
import { ChatDrawer } from "./chat/ChatDrawer";
import { useChat } from "./chat/useChat";
import { CloudSyncService } from "./data/CloudSyncService";
import { DatabaseManager } from "./data/DatabaseManager";
import { DataMiddleware, DATA_STATES } from "./data/DataMiddleware";
import { LoggingService } from "./data/LoggingService";
import { OAuthFlow } from "./security/OAuthFlow";
import { SECURITY_STATES, SecurityGuard } from "./security/SecurityGuard";
import {
  firebaseAuth,
  firebaseConfigured,
  firebaseFirestore,
  firebaseProjectId,
} from "./security/firebase";

type ConnectionState = "checking" | "connected" | "unavailable";

export function App() {
  const [connection, setConnection] = useState<ConnectionState>("checking");
  const [securityState, setSecurityState] = useState<string>(
    firebaseConfigured ? SECURITY_STATES.INITIALIZING : SECURITY_STATES.PUBLIC,
  );
  const [authNotice, setAuthNotice] = useState("");
  const [dataState, setDataState] = useState<string>(DATA_STATES.LOADING);
  const [syncState, setSyncState] = useState<string>(
    firebaseConfigured ? "waiting_for_auth" : "local_only",
  );
  const [aiState, setAiState] = useState("checking");
  const [voiceState, setVoiceState] = useState<string>(
    VOICE_STATES.SERVICE_LOADING,
  );
  const voiceRef = useRef<VoiceService | null>(null);
  const chatButtonRef = useRef<HTMLButtonElement>(null);
  const chat = useChat();
  const secureStorageReady = globalThis.crypto?.subtle !== undefined;

  useEffect(() => {
    const controller = new AbortController();
    void fetchLiveness(controller.signal)
      .then(() => setConnection("connected"))
      .catch(() => setConnection("unavailable"));
    return () => controller.abort();
  }, []);

  useEffect(() => {
    const voice = new VoiceService({ systemLog: new SystemLog() });
    voiceRef.current = voice;
    const onVoiceState = (event: Event) => {
      if (!(event instanceof CustomEvent)) return;
      const detail: unknown = event.detail;
      if (
        typeof detail === "object" &&
        detail !== null &&
        "state" in detail &&
        typeof detail.state === "string"
      ) {
        setVoiceState(detail.state);
      }
    };
    voice.addEventListener("voiceStateChanged", onVoiceState);
    void Promise.allSettled(
      ["local", "embedding", "reranker", "stt", "tts"].map((service) =>
        requestAI<{ service_status: string }>(`/health/${service}`, {
          timeoutMs: 2_000,
        }),
      ),
    ).then((results) =>
      setAiState(
        results.some(
          (result) =>
            result.status === "fulfilled" &&
            result.value.service_status === "READY",
        )
          ? "available"
          : "degraded",
      ),
    );
    return () => {
      voice.removeEventListener("voiceStateChanged", onVoiceState);
      voice.dispose();
      voiceRef.current = null;
    };
  }, []);

  useEffect(() => {
    const database = new DatabaseManager();
    const cloudSync = new CloudSyncService(database, {
      firestore: firebaseFirestore,
      auth: firebaseAuth,
    });
    const middleware = new DataMiddleware(database, { cloudSync });
    const logger = new LoggingService(database);
    const unsubscribe = middleware.subscribe((snapshot) => {
      const state = snapshot["state"];
      if (typeof state === "string") setDataState(state);
    });
    const onSyncState = (event: Event) => {
      if (!(event instanceof CustomEvent)) return;
      const detail: unknown = event.detail;
      if (
        typeof detail === "object" &&
        detail !== null &&
        "state" in detail &&
        typeof detail.state === "string"
      ) {
        setSyncState(detail.state);
      }
    };
    cloudSync.addEventListener("syncStateChanged", onSyncState);
    void middleware
      .initialize()
      .then(() => logger.log("data_middleware_initialized"));
    return () => {
      unsubscribe();
      logger.destroy();
      cloudSync.removeEventListener("syncStateChanged", onSyncState);
      middleware.destroy();
    };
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
    void flow
      .signInWithGoogle()
      .then((result) => {
        setAuthNotice(
          result.state === "AUTH_PERMISSION_REQUIRED"
            ? "Browser permission is required to continue sign-in."
            : "Sign-in completed.",
        );
      })
      .catch(() =>
        setAuthNotice("Sign-in failed. Public mode remains available."),
      );
  };

  const verifying =
    securityState === SECURITY_STATES.INITIALIZING ||
    securityState === SECURITY_STATES.VERIFYING;

  return (
    <>
      <main className="shell" data-testid="dashboard-shell">
        <section className="hero" aria-labelledby="page-title">
          <p className="eyebrow">OMAI CONTROL PLANE</p>
          <h1 id="page-title">Agent orchestration starts here.</h1>
          <p className="summary">
            The Stage 3 shell is connected to the FastAPI control plane and
            ready for task, agent, and terminal workflows.
          </p>
          <div
            className={`status status--${connection}`}
            role="status"
            aria-live="polite"
          >
            <span className="status__dot" aria-hidden="true" />
            Backend: {connection}
          </div>
          <button
            ref={chatButtonRef}
            className="chat-toggle"
            type="button"
            aria-label="Open OMAI Chat"
            aria-haspopup="dialog"
            aria-expanded={chat.isOpen}
            aria-controls="omai-chat-drawer"
            onClick={() => chat.open()}
          >
            <span className="chat-toggle__icon" aria-hidden="true">
              ◇
            </span>
            <span>Open OMAI Chat</span>
            {chat.unreadCount > 0 ? (
              <span
                className="chat-toggle__badge"
                aria-label={`${chat.unreadCount} unread messages`}
              >
                {chat.unreadCount}
              </span>
            ) : null}
          </button>
          <div className="security-grid">
            <section className="security-card" aria-live="polite">
              <span className="security-card__label">Secure storage</span>
              <strong>
                {secureStorageReady
                  ? "AES-256 ready"
                  : "Secure Storage Initializing"}
              </strong>
            </section>
            <section
              className="security-card"
              aria-busy={verifying}
              aria-live="polite"
            >
              <span className="security-card__label">Identity guard</span>
              {verifying ? (
                <span className="skeleton">Verifying session…</span>
              ) : (
                <strong>{securityState}</strong>
              )}
            </section>
            <section
              className="security-card"
              aria-busy={dataState === DATA_STATES.LOADING}
              aria-live="polite"
            >
              <span className="security-card__label">Local data</span>
              {dataState === DATA_STATES.LOADING ? (
                <span className="skeleton">Loading…</span>
              ) : (
                <strong>{dataState}</strong>
              )}
            </section>
            <section className="security-card" aria-live="polite">
              <span className="security-card__label">Cloud sync</span>
              <strong>{syncState}</strong>
            </section>
            <section className="security-card" aria-live="polite">
              <span className="security-card__label">AI services</span>
              <strong>{aiState}</strong>
            </section>
            <section className="security-card" aria-live="polite">
              <span className="security-card__label">Voice</span>
              <strong>
                {voiceState === VOICE_STATES.DISABLED
                  ? "Voice Disabled"
                  : voiceState}
              </strong>
            </section>
          </div>
          <button
            className="auth-button"
            type="button"
            disabled={
              voiceState === VOICE_STATES.DISABLED ||
              voiceState === VOICE_STATES.PERMISSION_PENDING
            }
            onClick={() => void voiceRef.current?.requestMicAccess()}
          >
            {voiceState === VOICE_STATES.PERMISSION_PENDING
              ? "Waiting for microphone permission…"
              : "Enable Voice"}
          </button>
          {firebaseConfigured && securityState === SECURITY_STATES.PUBLIC ? (
            <button className="auth-button" type="button" onClick={signIn}>
              Continue with Google
            </button>
          ) : null}
          {!firebaseConfigured ? (
            <p className="public-note">
              Firebase is not configured; public mode is active.
            </p>
          ) : null}
          {authNotice ? (
            <p className="public-note" role="status">
              {authNotice}
            </p>
          ) : null}
        </section>
      </main>
      <ChatDrawer chat={chat} openerRef={chatButtonRef} />
    </>
  );
}
