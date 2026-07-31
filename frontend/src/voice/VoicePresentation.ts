import type { VoiceDaemonSnapshot } from "../ai/VoiceDaemonService";
import type { VoiceOrbState } from "./VoiceOrb";

type PrimaryAction =
  | { label: "Start Assistant"; command: "enable" }
  | { label: "Stop Assistant"; command: "disable" | "stop_speaking" }
  | { label: "Start Listening"; command: "wake" }
  | { label: "Stop Speaking"; command: "stop_speaking" }
  | { label: "Retry Connection"; command: "refresh" };

export interface VoicePresentation {
  orb: VoiceOrbState;
  status: string;
  action: PrimaryAction;
}

const includesAny = (value: string, candidates: string[]) =>
  candidates.some((candidate) => value.toLowerCase().includes(candidate));

export function getVoicePresentation(
  snapshot: VoiceDaemonSnapshot,
): VoicePresentation {
  const error = snapshot.lastError.toLowerCase();
  if (includesAny(error, ["permission", "microphone access", "access denied"])) {
    return {
      orb: "error",
      status:
        "Microphone permission is blocked. Enable microphone access in Windows Privacy settings.",
      action: { label: "Retry Connection", command: "refresh" },
    };
  }
  if (!snapshot.connected) {
    const starting = snapshot.recovery === "STARTING";
    return {
      orb: starting ? "starting" : "offline",
      status: starting
        ? "Backend is starting…"
        : "OMAI services are offline. Start the local services and retry.",
      action: { label: "Retry Connection", command: "refresh" },
    };
  }
  if (snapshot.daemon === "UNAVAILABLE") {
    return {
      orb: "error",
      status: "The main backend is online, but the voice service is unavailable.",
      action: { label: "Retry Connection", command: "refresh" },
    };
  }
  if (
    [snapshot.stt, snapshot.tts, snapshot.vad].some((value) =>
      ["AVAILABLE", "LOADING", "UNKNOWN"].includes(value),
    ) ||
    ["STARTING", "RECOVERING"].includes(snapshot.state)
  ) {
    return {
      orb: "starting",
      status: "Voice models are loading. This may take longer on the first start.",
      action: { label: "Retry Connection", command: "refresh" },
    };
  }
  if (snapshot.state === "DISABLED") {
    return {
      orb: "idle",
      status: "OMAI voice is off.",
      action: { label: "Start Assistant", command: "enable" },
    };
  }
  if (
    ["TRANSCRIBING", "ROUTING", "GENERATING"].includes(snapshot.state)
  ) {
    return {
      orb: "processing",
      status: "Thinking…",
      action: { label: "Stop Assistant", command: "stop_speaking" },
    };
  }
  if (snapshot.state === "SPEAKING" || snapshot.speaking) {
    return {
      orb: "speaking",
      status: "Speaking…",
      action: { label: "Stop Speaking", command: "stop_speaking" },
    };
  }
  if (
    ["WAKE_DETECTED", "LISTENING", "ACTIVE_CONVERSATION"].includes(
      snapshot.state,
    )
  ) {
    return {
      orb: "listening",
      status: "Listening…",
      action: { label: "Stop Assistant", command: "disable" },
    };
  }
  if (snapshot.state === "INTERRUPTED") {
    return {
      orb: "interrupted",
      status: "Response stopped. Ready when you are.",
      action: { label: "Start Listening", command: "wake" },
    };
  }
  if (["ERROR", "DEGRADED"].includes(snapshot.state)) {
    return {
      orb: "error",
      status:
        snapshot.lastError ||
        "A recoverable voice error occurred. Retry the connection.",
      action: { label: "Retry Connection", command: "refresh" },
    };
  }
  return {
    orb: "idle",
    status: `OMAI is ready — say “${snapshot.wakePhrase}” or start listening.`,
    action: { label: "Start Listening", command: "wake" },
  };
}
