import { useEffect, useRef, useState } from "react";

import {
  VoiceDaemonService,
  type VoiceDaemonCommand,
  type VoiceDaemonSnapshot,
} from "../ai/VoiceDaemonService";
import { VoiceConversation } from "./VoiceConversation";
import { VoiceOrb } from "./VoiceOrb";
import { getVoicePresentation } from "./VoicePresentation";
import { VoiceSettings } from "./VoiceSettings";

interface VoiceDashboardProps {
  submitChat: (
    text: string,
    onText?: (chunk: string) => void,
  ) => Promise<string | null>;
  openConversation: () => void;
  service?: VoiceDaemonService;
  onStatus?: (snapshot: VoiceDaemonSnapshot) => void;
}

export function VoiceDashboard({
  openConversation,
  service: providedService,
  onStatus,
}: VoiceDashboardProps) {
  const ownedService = useRef<VoiceDaemonService | null>(null);
  if (ownedService.current === null)
    ownedService.current = providedService ?? new VoiceDaemonService();
  const service = ownedService.current;
  const [status, setStatus] = useState<VoiceDaemonSnapshot>(() =>
    service.snapshot(),
  );
  const [pending, setPending] = useState("");
  const [controlError, setControlError] = useState("");
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [conversationCleared, setConversationCleared] = useState(false);
  const clearedContent = useRef({
    finalTranscript: "",
    assistantResponse: "",
  });

  useEffect(() => {
    const onSnapshot = (event: Event) => {
      if (!(event instanceof CustomEvent)) return;
      const snapshot = event.detail as VoiceDaemonSnapshot;
      if (
        snapshot.finalTranscript !== clearedContent.current.finalTranscript ||
        snapshot.assistantResponse !== clearedContent.current.assistantResponse
      ) {
        setConversationCleared(false);
      }
      setStatus(snapshot);
      onStatus?.(snapshot);
    };
    service.addEventListener("snapshot", onSnapshot);
    void service.start().catch((error: unknown) =>
      setControlError(
        error instanceof Error ? error.message : "Voice daemon unavailable",
      ),
    );
    return () => {
      service.removeEventListener("snapshot", onSnapshot);
      service.stop();
    };
  }, [onStatus, service]);

  const runControl = async (
    command: VoiceDaemonCommand | "refresh",
    value?: string | number | boolean,
  ) => {
    setPending(command);
    setControlError("");
    try {
      if (command === "refresh") await service.refresh();
      else await service.control(command, value);
    } catch (error) {
      setControlError(
        error instanceof Error ? error.message : "Voice command failed",
      );
    } finally {
      setPending("");
    }
  };

  const clearConversation = () => {
    clearedContent.current = {
      finalTranscript: status.finalTranscript,
      assistantResponse: status.assistantResponse,
    };
    setConversationCleared(true);
  };

  const presentation = getVoicePresentation(status);
  const busy = pending !== "";

  return (
    <section
      className="voice-jarvis"
      data-state={presentation.orb}
      data-testid="voice-daemon-dashboard"
    >
      <div className="voice-jarvis__main">
        <VoiceOrb state={presentation.orb} label={presentation.status} />
        <p className="voice-jarvis__status" role="status">
          {presentation.status}
        </p>
        <button
          className="voice-primary-control"
          type="button"
          disabled={busy}
          onClick={() => void runControl(presentation.action.command)}
        >
          {busy ? "Please wait…" : presentation.action.label}
        </button>
      </div>

      <VoiceConversation
        finalTranscript={status.finalTranscript}
        partialTranscript={status.partialTranscript}
        assistantResponse={status.assistantResponse}
        cleared={conversationCleared}
      />

      <nav className="voice-quick-controls" aria-label="Voice controls">
        <button
          type="button"
          disabled={busy || !status.connected}
          onClick={() => void runControl("replay")}
        >
          Replay
        </button>
        <button
          type="button"
          disabled={
            busy ||
            !["processing", "speaking"].includes(presentation.orb)
          }
          onClick={() => void runControl("stop_speaking")}
        >
          Stop speaking
        </button>
        <button type="button" onClick={() => setSettingsOpen(true)}>
          Settings
        </button>
        <button type="button" onClick={clearConversation}>
          Clear conversation
        </button>
        <button type="button" onClick={openConversation}>
          Open chat
        </button>
      </nav>

      {controlError ? (
        <p className="voice-jarvis__error" role="alert">
          {controlError}
        </p>
      ) : null}

      <VoiceSettings
        open={settingsOpen}
        status={status}
        onClose={() => setSettingsOpen(false)}
        onControl={(command, value) => void runControl(command, value)}
      />
    </section>
  );
}
