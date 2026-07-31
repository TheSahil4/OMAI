// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  VoiceDaemonService,
  normalizeVoiceDaemonStatus,
  type VoiceDaemonCommand,
  type VoiceDaemonSnapshot,
} from "../ai/VoiceDaemonService";
import { VoiceDashboard } from "./VoiceDashboard";

class DashboardVoiceService extends VoiceDaemonService {
  readonly controlSpy = vi.fn<
    (command: VoiceDaemonCommand, value?: string | number | boolean) => void
  >();
  readonly refreshSpy = vi.fn<() => void>();

  constructor(private status: VoiceDaemonSnapshot) {
    super();
  }

  override snapshot(): VoiceDaemonSnapshot {
    return this.status;
  }

  override start(): Promise<void> {
    return Promise.resolve();
  }

  override stop(): void {}

  override control(
    command: VoiceDaemonCommand,
    value?: string | number | boolean,
  ): Promise<VoiceDaemonSnapshot> {
    this.controlSpy(command, value);
    return Promise.resolve(this.status);
  }

  override refresh(): Promise<VoiceDaemonSnapshot> {
    this.refreshSpy();
    return Promise.resolve(this.status);
  }
}

const readyStatus = (extra: Record<string, unknown> = {}) =>
  normalizeVoiceDaemonStatus({
    connected: true,
    daemon: "READY",
    supervisor: "READY",
    state: "ALWAYS_ON_WAKE_MODE",
    wake_phrase: "Hey LiveKit",
    microphone_owned: true,
    listening: true,
    worker_health: { stt: "READY", tts: "READY", vad: "READY" },
    input_devices: [{ id: 3, name: "USB microphone" }],
    output_devices: [{ id: 6, name: "USB speaker" }],
    selected_input_device: 3,
    selected_output_device: 6,
    ...extra,
  });

const renderDashboard = (status = readyStatus()) => {
  const service = new DashboardVoiceService(status);
  const view = render(
    <VoiceDashboard
      submitChat={() => Promise.resolve(null)}
      openConversation={vi.fn()}
      service={service}
    />,
  );
  return { service, ...view };
};

afterEach(cleanup);

describe("VoiceDashboard Jarvis controls", () => {
  it("renders idle state and uses the wake command as its primary action", async () => {
    const { service } = renderDashboard();
    expect(screen.getByTestId("voice-orb").getAttribute("data-state")).toBe(
      "idle",
    );
    fireEvent.click(screen.getByRole("button", { name: "Start Listening" }));
    await waitFor(() =>
      expect(service.controlSpy).toHaveBeenCalledWith("wake", undefined),
    );
  });

  it("renders listening, processing, and speaking states with correct actions", () => {
    const states = [
      ["LISTENING", "listening", "Stop Assistant"],
      ["GENERATING", "processing", "Stop Assistant"],
      ["SPEAKING", "speaking", "Stop Speaking"],
    ] as const;
    for (const [state, orb, action] of states) {
      const view = render(
        <VoiceDashboard
          submitChat={() => Promise.resolve(null)}
          openConversation={vi.fn()}
          service={new DashboardVoiceService(readyStatus({ state }))}
        />,
      );
      expect(screen.getByTestId("voice-orb").getAttribute("data-state")).toBe(
        orb,
      );
      expect(screen.getByRole("button", { name: action })).toBeTruthy();
      view.unmount();
    }
  });

  it("shows starting, offline, model-loading, daemon, and microphone errors", () => {
    const cases = [
      [
        { ...readyStatus(), connected: false, recovery: "STARTING" },
        "Backend is starting…",
      ],
      [
        {
          ...readyStatus(),
          connected: false,
          recovery: "RECONNECTING",
        },
        "OMAI services are offline. Start the local services and retry.",
      ],
      [
        readyStatus({
          state: "STARTING",
          worker_health: { stt: "AVAILABLE", tts: "AVAILABLE", vad: "AVAILABLE" },
        }),
        "Voice models are loading. This may take longer on the first start.",
      ],
      [
        { ...readyStatus(), daemon: "UNAVAILABLE" },
        "The main backend is online, but the voice service is unavailable.",
      ],
      [
        readyStatus({ last_error: "microphone permission denied" }),
        "Microphone permission is blocked. Enable microphone access in Windows Privacy settings.",
      ],
    ] as const;
    for (const [status, message] of cases) {
      const view = renderDashboard(status);
      expect(screen.getByText(message)).toBeTruthy();
      view.unmount();
    }
  });

  it("renders partial and streamed conversation without diagnostics", () => {
    renderDashboard(
      readyStatus({
        state: "GENERATING",
        final_transcript: "What is the status?",
        partial_transcript: "next question",
        assistant_response: "All local services are ready.",
      }),
    );
    expect(screen.getByText("What is the status?")).toBeTruthy();
    expect(screen.getByText(/next question/)).toBeTruthy();
    expect(screen.getByText("All local services are ready.")).toBeTruthy();
    expect(screen.queryByText(/queue health/i)).toBeNull();
  });

  it("opens settings, preserves numeric devices, replays, and closes settings", async () => {
    const { service } = renderDashboard();
    fireEvent.click(screen.getByRole("button", { name: "Replay" }));
    await waitFor(() =>
      expect(service.controlSpy).toHaveBeenCalledWith("replay", undefined),
    );

    fireEvent.click(screen.getByRole("button", { name: "Settings" }));
    expect(screen.getByRole("dialog", { name: "Voice settings" })).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Microphone"), {
      target: { value: "3" },
    });
    fireEvent.change(screen.getByLabelText("Speaker"), {
      target: { value: "6" },
    });
    await waitFor(() => {
      expect(service.controlSpy).toHaveBeenCalledWith("set_input_device", 3);
      expect(service.controlSpy).toHaveBeenCalledWith("set_output_device", 6);
    });
    fireEvent.click(screen.getByRole("button", { name: "Close settings" }));
    expect(screen.queryByRole("dialog", { name: "Voice settings" })).toBeNull();
  });
});
