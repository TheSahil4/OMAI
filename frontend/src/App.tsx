import { useEffect, useState } from "react";

import { fetchLiveness } from "./api";

type ConnectionState = "checking" | "connected" | "unavailable";

export function App() {
  const [connection, setConnection] = useState<ConnectionState>("checking");

  useEffect(() => {
    const controller = new AbortController();
    void fetchLiveness(controller.signal)
      .then(() => setConnection("connected"))
      .catch(() => setConnection("unavailable"));
    return () => controller.abort();
  }, []);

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
      </section>
    </main>
  );
}
