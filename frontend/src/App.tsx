import { useEffect, useRef, useState } from "react";

import {
  watchBackendHealth,
  type BackendConnectionState,
  requestAI,
} from "./api";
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
import { VoiceDashboard } from "./voice/VoiceDashboard";
import { VisionPanel } from "./vision/VisionPanel";
import { AutomationPanel } from "./automation/AutomationPanel";

export function App() {
  const [connection, setConnection] =
    useState<BackendConnectionState>("checking");
  const [securityState, setSecurityState] = useState<string>(
    firebaseConfigured ? SECURITY_STATES.INITIALIZING : SECURITY_STATES.PUBLIC,
  );
  const [authNotice, setAuthNotice] = useState("");
  const [dataState, setDataState] = useState<string>(DATA_STATES.LOADING);
  const [syncState, setSyncState] = useState<string>(
    firebaseConfigured ? "waiting_for_auth" : "local_only",
  );
  const [aiState, setAiState] = useState("checking");
  const [workspace, setWorkspace] = useState<"voice" | "vision" | "automation">("voice");
  const chatButtonRef = useRef<HTMLButtonElement>(null);
  const chat = useChat();
  const secureStorageReady = globalThis.crypto?.subtle !== undefined;

  useEffect(() => {
    return watchBackendHealth(setConnection);
  }, []);

  useEffect(() => {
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

  const backendLabel: Record<BackendConnectionState, string> = {
    checking: "Checking backend",
    starting: "Backend is starting",
    connected: "Backend online",
    unavailable: "Backend offline",
  };

  return (
    <>
      <main
        className="shell"
        data-testid="dashboard-shell"
        data-security-state={securityState}
        data-data-state={dataState}
        data-sync-state={syncState}
        data-ai-state={aiState}
        data-secure-storage={secureStorageReady ? "ready" : "initializing"}
      >
        <section className="hero hero--voice" aria-labelledby="page-title">
          <div className="app-heading">
            <div>
              <p className="eyebrow">OMAI AI OPERATING SYSTEM</p>
              <h1 id="page-title">
                {workspace === "voice"
                  ? "Your assistant, ready when you are."
                  : workspace === "vision"
                    ? "Understand what is on your screen."
                    : "Automate safely, with every action verified."}
              </h1>
            </div>
          <div
            className={`status status--${connection}`}
            role="status"
            aria-live="polite"
          >
            <span className="status__dot" aria-hidden="true" />
              {backendLabel[connection]}
            </div>
          </div>
          <nav className="workspace-tabs" aria-label="OMAI workspace">
            <button
              type="button"
              aria-current={workspace === "voice" ? "page" : undefined}
              onClick={() => setWorkspace("voice")}
            >
              Voice
            </button>
            <button
              type="button"
              aria-current={workspace === "vision" ? "page" : undefined}
              onClick={() => setWorkspace("vision")}
            >
              Vision
            </button>
            <button
              type="button"
              aria-current={workspace === "automation" ? "page" : undefined}
              onClick={() => setWorkspace("automation")}
            >
              Automation
            </button>
          </nav>
          {workspace === "voice" ? (
            <VoiceDashboard
              submitChat={(text, onText) =>
                chat.sendMessage(text, "voice-chat", onText)
              }
              openConversation={chat.open}
            />
          ) : workspace === "vision" ? (
            <VisionPanel />
          ) : (
            <AutomationPanel />
          )}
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
