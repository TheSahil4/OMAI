import { API_BASE_URL } from "../api";

const configuredDaemonUrl: unknown = import.meta.env.VITE_VOICE_DAEMON_URL;

export const VOICE_DAEMON_BASE_URL =
  typeof configuredDaemonUrl === "string" && configuredDaemonUrl.length > 0
    ? configuredDaemonUrl.replace(/\/$/, "")
    : `${API_BASE_URL}/api/v1/voice/daemon`;

export type VoiceDaemonMode =
  | "STARTING"
  | "ALWAYS_ON_WAKE_MODE"
  | "WAKE_DETECTED"
  | "LISTENING"
  | "TRANSCRIBING"
  | "ROUTING"
  | "GENERATING"
  | "SPEAKING"
  | "INTERRUPTED"
  | "ACTIVE_CONVERSATION"
  | "SLEEPING"
  | "DISABLED"
  | "DEGRADED"
  | "RECOVERING"
  | "ERROR"
  | "SHUTTING_DOWN"
  | "UNKNOWN";

export interface VoiceQueueStatus {
  name: string;
  depth: number;
  capacity: number | null;
  waitMs: number | null;
  status: string;
}

export interface VoiceLatencyStatus {
  wakeMs: number | null;
  endpointMs: number | null;
  sttMs: number | null;
  firstTokenMs: number | null;
  firstAudioMs: number | null;
  totalMs: number | null;
}

export interface VoiceAudioDevice {
  id: string | number;
  label: string;
  isDefault: boolean;
}

export interface VoiceTimelineEvent {
  event: string;
  at: string;
  detail?: string;
}

export interface VoiceDaemonSnapshot {
  connected: boolean;
  autoStartInstalled: boolean | null;
  supervisor: string;
  daemon: string;
  state: VoiceDaemonMode;
  wakeListening: boolean;
  conversationActive: boolean;
  partialTranscript: string;
  finalTranscript: string;
  assistantResponse: string;
  wakePhrase: string;
  stt: string;
  tts: string;
  vad: string;
  listening: boolean;
  speaking: boolean;
  duplexMode: string;
  route: string;
  model: string;
  conversationTimeoutSeconds: number;
  conversationRemainingSeconds: number | null;
  personality: string;
  queues: VoiceQueueStatus[];
  latency: VoiceLatencyStatus;
  inputDevices: VoiceAudioDevice[];
  outputDevices: VoiceAudioDevice[];
  selectedInputDevice: string | number;
  selectedOutputDevice: string | number;
  microphoneOwned: boolean;
  sampleRate: number | null;
  recovery: string;
  lastError: string;
  interactionId: string | null;
  events: VoiceTimelineEvent[];
  updatedAt: string | null;
}

export type VoiceDaemonCommand =
  | "enable"
  | "disable"
  | "wake"
  | "sleep"
  | "stop_speaking"
  | "pause"
  | "continue"
  | "replay"
  | "stay_awake"
  | "set_personality"
  | "set_conversation_timeout"
  | "set_input_device"
  | "set_output_device"
  | "test_microphone"
  | "test_speaker";

export const VOICE_DAEMON_EVENT_TYPES = [
  "daemon_ready",
  "state_changed",
  "wake_detected",
  "speech_started",
  "speech_ended",
  "partial_transcript",
  "final_transcript",
  "request_started",
  "thinking",
  "display_chunk",
  "assistant_final",
  "response_completed",
  "tts_started",
  "tts_audio_ready",
  "queue_metrics",
  "playback_started",
  "playback_completed",
  "interrupted",
  "recoverable_error",
  "fatal_error",
  "device_changed",
  "worker_health_changed",
  "stale_tts_rejected",
  "recovery",
  "error",
] as const;

interface VoiceDaemonServiceOptions {
  baseUrl?: string;
  fetcher?: typeof fetch;
  eventSourceFactory?: (url: string) => EventSource;
  pollIntervalMs?: number;
  maximumBackoffMs?: number;
}

const EMPTY_LATENCY: VoiceLatencyStatus = {
  wakeMs: null,
  endpointMs: null,
  sttMs: null,
  firstTokenMs: null,
  firstAudioMs: null,
  totalMs: null,
};

const EMPTY_SNAPSHOT: VoiceDaemonSnapshot = {
  connected: false,
  autoStartInstalled: null,
  supervisor: "UNKNOWN",
  daemon: "UNAVAILABLE",
  state: "UNKNOWN",
  wakeListening: false,
  conversationActive: false,
  partialTranscript: "",
  finalTranscript: "",
  assistantResponse: "",
  wakePhrase: "Hey LiveKit",
  stt: "UNKNOWN",
  tts: "UNKNOWN",
  vad: "UNKNOWN",
  listening: false,
  speaking: false,
  duplexMode: "HALF_DUPLEX",
  route: "Not selected",
  model: "Not selected",
  conversationTimeoutSeconds: 30,
  conversationRemainingSeconds: null,
  personality: "Jarvis",
  queues: [],
  latency: EMPTY_LATENCY,
  inputDevices: [],
  outputDevices: [],
  selectedInputDevice: "",
  selectedOutputDevice: "",
  microphoneOwned: false,
  sampleRate: null,
  recovery: "STARTING",
  lastError: "",
  interactionId: null,
  events: [],
  updatedAt: null,
};

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

const stringValue = (value: unknown, fallback = "") =>
  typeof value === "string" ? value : fallback;

const numberValue = (value: unknown, fallback: number | null = null) =>
  typeof value === "number" && Number.isFinite(value) ? value : fallback;

const booleanValue = (value: unknown, fallback = false) =>
  typeof value === "boolean" ? value : fallback;

const deviceIdValue = (
  value: unknown,
  fallback: string | number,
): string | number =>
  typeof value === "number" || typeof value === "string" ? value : fallback;

const pick = (record: Record<string, unknown>, ...keys: string[]) => {
  for (const key of keys) if (record[key] !== undefined) return record[key];
  return undefined;
};

function normalizeDevices(value: unknown): VoiceAudioDevice[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((entry) => {
    if (!isRecord(entry)) return [];
    const rawId = pick(entry, "id", "device_id", "deviceId");
    const id =
      typeof rawId === "number" && Number.isInteger(rawId)
        ? rawId
        : stringValue(rawId);
    if (id === "") return [];
    return [
      {
        id,
        label: stringValue(pick(entry, "label", "name"), String(id)),
        isDefault: booleanValue(pick(entry, "is_default", "isDefault")),
      },
    ];
  });
}

function normalizeQueues(value: unknown): VoiceQueueStatus[] {
  const entries = Array.isArray(value)
    ? value
    : isRecord(value)
      ? Object.entries(value).map(([name, item]) =>
          isRecord(item) ? { name, ...item } : { name, depth: item },
        )
      : [];
  return entries.flatMap((entry) => {
    if (!isRecord(entry)) return [];
    return [
      {
        name: stringValue(entry.name, "queue"),
        depth: numberValue(pick(entry, "depth", "queue_depth"), 0) ?? 0,
        capacity: numberValue(pick(entry, "capacity", "max_capacity")),
        waitMs: numberValue(pick(entry, "wait_ms", "waiting_ms", "waitMs")),
        status: stringValue(entry.status, "READY"),
      },
    ];
  });
}

function normalizeEvents(value: unknown): VoiceTimelineEvent[] {
  if (!Array.isArray(value)) return [];
  return value.slice(-20).flatMap((entry) => {
    if (!isRecord(entry)) return [];
    return [
      {
        event: stringValue(pick(entry, "event", "event_type", "state"), "event"),
        at: stringValue(pick(entry, "at", "timestamp"), new Date().toISOString()),
        detail: stringValue(pick(entry, "detail", "message")) || undefined,
      },
    ];
  });
}

function normalizeMode(value: unknown): VoiceDaemonMode {
  const state = stringValue(value, "UNKNOWN").toUpperCase();
  const modes: VoiceDaemonMode[] = [
    "STARTING",
    "ALWAYS_ON_WAKE_MODE",
    "WAKE_DETECTED",
    "LISTENING",
    "TRANSCRIBING",
    "ROUTING",
    "GENERATING",
    "SPEAKING",
    "INTERRUPTED",
    "ACTIVE_CONVERSATION",
    "SLEEPING",
    "DISABLED",
    "DEGRADED",
    "RECOVERING",
    "ERROR",
    "SHUTTING_DOWN",
    "UNKNOWN",
  ];
  return modes.includes(state as VoiceDaemonMode)
    ? (state as VoiceDaemonMode)
    : "UNKNOWN";
}

export function normalizeVoiceDaemonStatus(
  payload: unknown,
  previous: VoiceDaemonSnapshot = EMPTY_SNAPSHOT,
): VoiceDaemonSnapshot {
  if (!isRecord(payload)) return previous;
  const eventPayload = isRecord(payload.payload) ? payload.payload : {};
  const statusPayload = isRecord(payload.status) ? payload.status : {};
  const root = { ...payload, ...statusPayload, ...eventPayload };
  const eventType = stringValue(payload.type);
  if (eventType === "partial_transcript") {
    root.partial_transcript = stringValue(eventPayload.text);
  } else if (eventType === "final_transcript") {
    root.final_transcript = stringValue(eventPayload.text);
    root.partial_transcript = "";
  } else if (eventType === "state_changed") {
    root.state = pick(eventPayload, "state", "mode") ?? payload.state;
  } else if (eventType === "request_started") {
    root.assistant_response = "";
  } else if (eventType === "display_chunk") {
    root.assistant_response =
      previous.assistantResponse + stringValue(eventPayload.text);
  } else if (eventType === "assistant_final") {
    root.assistant_response =
      stringValue(eventPayload.text) || previous.assistantResponse;
  } else if (eventType === "interrupted") {
    root.assistant_response = "";
  }
  const transcript = isRecord(root.transcript) ? root.transcript : {};
  const routing = isRecord(root.routing) ? root.routing : {};
  const audio = isRecord(root.audio) ? root.audio : {};
  const latency = isRecord(root.latency) ? root.latency : {};
  const devices = isRecord(root.devices) ? root.devices : {};
  const workerHealth = isRecord(root.worker_health) ? root.worker_health : {};
  const state = normalizeMode(pick(root, "state", "mode", "voice_state"));
  return {
    connected: true,
    autoStartInstalled:
      typeof pick(root, "autostart_installed", "autoStartInstalled") ===
      "boolean"
        ? booleanValue(
            pick(root, "autostart_installed", "autoStartInstalled"),
          )
        : previous.autoStartInstalled,
    supervisor: stringValue(
      pick(root, "supervisor", "supervisor_status"),
      previous.supervisor,
    ).toUpperCase(),
    daemon: stringValue(
      pick(root, "daemon", "daemon_status", "service_status"),
      "RUNNING",
    ).toUpperCase(),
    state,
    wakeListening: booleanValue(
      pick(root, "wake_listening", "wakeListening"),
      state === "ALWAYS_ON_WAKE_MODE",
    ),
    conversationActive: booleanValue(
      pick(root, "conversation_active", "conversationActive"),
      state === "ACTIVE_CONVERSATION",
    ),
    partialTranscript: stringValue(
      pick(root, "partial_transcript", "partialTranscript") ??
        pick(transcript, "partial", "interim"),
      previous.partialTranscript,
    ),
    finalTranscript: stringValue(
      pick(root, "final_transcript", "finalTranscript") ??
        pick(transcript, "final", "text"),
      previous.finalTranscript,
    ),
    assistantResponse: stringValue(
      pick(root, "assistant_response", "assistantResponse"),
      previous.assistantResponse,
    ),
    wakePhrase: stringValue(
      pick(root, "wake_phrase", "wakePhrase"),
      previous.wakePhrase,
    ),
    stt: stringValue(workerHealth.stt, previous.stt).toUpperCase(),
    tts: stringValue(workerHealth.tts, previous.tts).toUpperCase(),
    vad: stringValue(workerHealth.vad, previous.vad).toUpperCase(),
    listening: booleanValue(
      root.listening,
      ["ALWAYS_ON_WAKE_MODE", "LISTENING", "ACTIVE_CONVERSATION"].includes(state),
    ),
    speaking: booleanValue(root.speaking, state === "SPEAKING"),
    duplexMode: stringValue(
      pick(root, "duplex_mode", "duplexMode"),
      previous.duplexMode,
    ),
    route: stringValue(
      pick(root, "route", "selected_route") ?? pick(routing, "route", "selected"),
      previous.route,
    ),
    model: stringValue(
      pick(root, "model", "selected_model") ?? pick(routing, "model"),
      previous.model,
    ),
    conversationTimeoutSeconds:
      numberValue(
        pick(root, "conversation_timeout_seconds", "conversationTimeoutSeconds"),
        previous.conversationTimeoutSeconds,
      ) ?? previous.conversationTimeoutSeconds,
    conversationRemainingSeconds: numberValue(
      pick(root, "conversation_remaining_seconds", "conversationRemainingSeconds"),
    ),
    personality: stringValue(root.personality, previous.personality),
    queues: normalizeQueues(pick(root, "queues", "queue_health", "queue_metrics")),
    latency: {
      wakeMs: numberValue(pick(latency, "wake_ms", "wakeMs")),
      endpointMs: numberValue(pick(latency, "endpoint_ms", "endpointMs")),
      sttMs: numberValue(pick(latency, "stt_ms", "sttMs")),
      firstTokenMs: numberValue(
        pick(latency, "first_token_ms", "firstTokenMs"),
      ),
      firstAudioMs: numberValue(
        pick(latency, "first_audio_ms", "firstAudioMs"),
      ),
      totalMs: numberValue(pick(latency, "total_ms", "totalMs")),
    },
    inputDevices: normalizeDevices(
      pick(root, "input_devices", "inputDevices") ?? devices.input,
    ),
    outputDevices: normalizeDevices(
      pick(root, "output_devices", "outputDevices") ?? devices.output,
    ),
    selectedInputDevice: deviceIdValue(
      pick(root, "selected_input_device", "selectedInputDevice") ??
        pick(audio, "input_device", "inputDevice"),
      previous.selectedInputDevice,
    ),
    selectedOutputDevice: deviceIdValue(
      pick(root, "selected_output_device", "selectedOutputDevice") ??
        pick(audio, "output_device", "outputDevice"),
      previous.selectedOutputDevice,
    ),
    microphoneOwned: booleanValue(
      pick(root, "microphone_owned", "microphoneOwned"),
      previous.microphoneOwned,
    ),
    sampleRate: numberValue(
      pick(root, "sample_rate", "sampleRate"),
      previous.sampleRate,
    ),
    recovery: stringValue(
      pick(root, "recovery", "recovery_state"),
      previous.recovery,
    ).toUpperCase(),
    lastError: stringValue(
      pick(root, "last_error", "lastError", "error"),
      previous.lastError,
    ),
    interactionId:
      stringValue(
        pick(root, "interaction_id", "interactionId", "current_interaction_id"),
      ) ||
      previous.interactionId,
    events:
      normalizeEvents(pick(root, "events", "timeline")).length > 0
        ? normalizeEvents(pick(root, "events", "timeline"))
        : eventType
          ? [
              ...previous.events,
              {
                event: eventType,
                at:
                  stringValue(payload.timestamp) || new Date().toISOString(),
                detail: stringValue(eventPayload.message) || undefined,
              },
            ].slice(-20)
          : previous.events,
    updatedAt:
      stringValue(pick(root, "updated_at", "updatedAt")) ||
      new Date().toISOString(),
  };
}

export class VoiceDaemonService extends EventTarget {
  readonly baseUrl: string;
  private readonly fetcher: typeof fetch;
  private readonly eventSourceFactory: (url: string) => EventSource;
  private readonly pollIntervalMs: number;
  private readonly maximumBackoffMs: number;
  private current: VoiceDaemonSnapshot = { ...EMPTY_SNAPSHOT };
  private eventSource: EventSource | null = null;
  private pollTimer: ReturnType<typeof setTimeout> | null = null;
  private refreshPromise: Promise<VoiceDaemonSnapshot> | null = null;
  private reconnectAttempt = 0;
  private everConnected = false;
  private started = false;

  constructor(options: VoiceDaemonServiceOptions = {}) {
    super();
    this.baseUrl = (options.baseUrl ?? VOICE_DAEMON_BASE_URL).replace(/\/$/, "");
    this.fetcher = options.fetcher ?? globalThis.fetch.bind(globalThis);
    this.eventSourceFactory =
      options.eventSourceFactory ?? ((url) => new EventSource(url));
    this.pollIntervalMs = options.pollIntervalMs ?? 5_000;
    this.maximumBackoffMs = options.maximumBackoffMs ?? 8_000;
  }

  snapshot(): VoiceDaemonSnapshot {
    return {
      ...this.current,
      latency: { ...this.current.latency },
      queues: [...this.current.queues],
      events: [...this.current.events],
    };
  }

  async start(): Promise<void> {
    if (this.started) return;
    this.started = true;
    await this.refresh();
    this.connectEvents();
    this.scheduleRefresh();
  }

  stop(): void {
    this.started = false;
    if (this.pollTimer !== null) clearTimeout(this.pollTimer);
    this.pollTimer = null;
    this.eventSource?.close();
    this.eventSource = null;
  }

  async refresh(): Promise<VoiceDaemonSnapshot> {
    if (this.refreshPromise !== null) return this.refreshPromise;
    this.refreshPromise = this.performRefresh();
    try {
      return await this.refreshPromise;
    } finally {
      this.refreshPromise = null;
    }
  }

  private async performRefresh(): Promise<VoiceDaemonSnapshot> {
    try {
      const payload = await this.getJson("/status");
      this.everConnected = true;
      this.reconnectAttempt = 0;
      this.update(normalizeVoiceDaemonStatus(payload, this.current));
      if (
        this.current.inputDevices.length === 0 ||
        this.current.outputDevices.length === 0
      ) {
        try {
          const devices = await this.getJson("/devices");
          this.update(normalizeVoiceDaemonStatus(devices, this.current));
        } catch {
          // The status connection is healthy; device recovery retries on the next poll.
        }
      }
      this.connectEvents();
    } catch (error) {
      this.reconnectAttempt += 1;
      if (error instanceof VoiceDaemonRequestError && error.status !== null) {
        this.everConnected = true;
        this.update({
          ...this.current,
          connected: true,
          daemon: "UNAVAILABLE",
          state: "DEGRADED",
          recovery: "VOICE_UNAVAILABLE",
          lastError:
            "The main backend is online, but the voice service is unavailable.",
        });
      } else {
        this.update({
          ...this.current,
          connected: false,
          daemon: "UNAVAILABLE",
          state: "DEGRADED",
          recovery: this.everConnected ? "RECONNECTING" : "STARTING",
          lastError:
            error instanceof Error ? error.message : "Voice daemon unavailable",
        });
      }
    }
    return this.snapshot();
  }

  async refreshDevices(): Promise<VoiceDaemonSnapshot> {
    try {
      const payload = await this.getJson("/devices");
      this.update(normalizeVoiceDaemonStatus(payload, this.current));
    } catch {
      // Device enumeration is optional; daemon health remains authoritative.
    }
    return this.snapshot();
  }

  async control(
    command: VoiceDaemonCommand,
    value?: string | number | boolean,
  ): Promise<VoiceDaemonSnapshot> {
    const response = await this.fetcher(`${this.baseUrl}/control`, {
      method: "POST",
      headers: { Accept: "application/json", "Content-Type": "application/json" },
      body: JSON.stringify(value === undefined ? { command } : { command, value }),
    });
    if (!response.ok)
      throw new Error(`Voice command failed with status ${response.status}`);
    const contentType = response.headers.get("content-type") ?? "";
    if (contentType.includes("application/json")) {
      this.update(
        normalizeVoiceDaemonStatus((await response.json()) as unknown, this.current),
      );
    } else {
      await this.refresh();
    }
    return this.snapshot();
  }

  private async getJson(path: string): Promise<unknown> {
    const response = await this.fetcher(`${this.baseUrl}${path}`, {
      headers: { Accept: "application/json" },
      signal: AbortSignal.timeout(3_000),
    });
    if (!response.ok)
      throw new VoiceDaemonRequestError(response.status);
    return (await response.json()) as unknown;
  }

  private scheduleRefresh(delayMs?: number): void {
    if (!this.started) return;
    if (this.pollTimer !== null) clearTimeout(this.pollTimer);
    const backoff =
      this.reconnectAttempt === 0
        ? this.pollIntervalMs
        : Math.min(
            1_000 * 2 ** Math.max(0, this.reconnectAttempt - 1),
            this.maximumBackoffMs,
          );
    this.pollTimer = setTimeout(() => {
      this.pollTimer = null;
      void this.refresh().finally(() => this.scheduleRefresh());
    }, delayMs ?? backoff);
  }

  private connectEvents(): void {
    if (!this.started || this.eventSource !== null) return;
    try {
      const source = this.eventSourceFactory(`${this.baseUrl}/events`);
      this.eventSource = source;
      const onEvent = (event: MessageEvent<string>) => {
        try {
          const payload = JSON.parse(event.data) as unknown;
          this.update(normalizeVoiceDaemonStatus(payload, this.current));
        } catch {
          this.update({ ...this.current, lastError: "Invalid daemon event" });
        }
      };
      source.onmessage = onEvent;
      for (const eventName of VOICE_DAEMON_EVENT_TYPES) {
        source.addEventListener(eventName, onEvent as EventListener);
      }
      source.onerror = () => {
        source.close();
        if (this.eventSource === source) this.eventSource = null;
        this.update({ ...this.current, recovery: "RECONNECTING" });
        this.scheduleRefresh(500);
      };
    } catch {
      this.eventSource = null;
    }
  }

  private update(snapshot: VoiceDaemonSnapshot): void {
    this.current = snapshot;
    this.dispatchEvent(
      new CustomEvent<VoiceDaemonSnapshot>("snapshot", {
        detail: this.snapshot(),
      }),
    );
  }
}

class VoiceDaemonRequestError extends Error {
  constructor(readonly status: number | null) {
    super(
      status === null
        ? "Voice daemon connection failed"
        : `Voice daemon request failed with status ${status}`,
    );
    this.name = "VoiceDaemonRequestError";
  }
}
