import { API_BASE_URL } from "../api";
import type {
  VoiceDaemonCommand,
  VoiceDaemonSnapshot,
} from "../ai/VoiceDaemonService";

interface VoiceSettingsProps {
  open: boolean;
  status: VoiceDaemonSnapshot;
  onClose: () => void;
  onControl: (
    command: VoiceDaemonCommand,
    value?: string | number | boolean,
  ) => void;
}

export function VoiceSettings({
  open,
  status,
  onClose,
  onControl,
}: VoiceSettingsProps) {
  if (!open) return null;

  return (
    <aside
      className="voice-settings-panel"
      role="dialog"
      aria-label="Voice settings"
    >
      <div className="voice-settings-panel__header">
        <div>
          <p className="eyebrow">VOICE SETTINGS</p>
          <h2>Assistant setup</h2>
        </div>
        <button type="button" onClick={onClose} aria-label="Close settings">
          Close
        </button>
      </div>

      <div className="voice-settings-panel__fields">
        <label>
          Wake phrase
          <output>{status.wakePhrase}</output>
        </label>
        <label>
          Conversation timeout
          <select
            value={status.conversationTimeoutSeconds}
            onChange={(event) =>
              onControl("set_conversation_timeout", Number(event.target.value))
            }
          >
            {[15, 30, 45, 60, 90, 120].map((seconds) => (
              <option key={seconds} value={seconds}>
                {seconds} seconds
              </option>
            ))}
          </select>
        </label>
        <label>
          Microphone
          <DeviceSelect
            value={status.selectedInputDevice}
            devices={status.inputDevices}
            fallback="No microphone detected"
            onChange={(value) => onControl("set_input_device", value)}
          />
        </label>
        <label>
          Speaker
          <DeviceSelect
            value={status.selectedOutputDevice}
            devices={status.outputDevices}
            fallback="No speaker detected"
            onChange={(value) => onControl("set_output_device", value)}
          />
        </label>
      </div>

      <section className="voice-component-health" aria-label="Component health">
        <h3>Local service health</h3>
        <dl>
          <Health label="Backend" value={status.connected ? "ONLINE" : "OFFLINE"} />
          <Health label="Supervisor" value={status.supervisor} />
          <Health label="Voice daemon" value={status.daemon} />
          <Health label="Speech recognition" value={status.stt} />
          <Health label="Speech synthesis" value={status.tts} />
          <Health label="Voice activity detection" value={status.vad} />
        </dl>
      </section>

      <details className="voice-settings-panel__diagnostics">
        <summary>Diagnostics</summary>
        <p>Backend URL: {API_BASE_URL}</p>
        <p>Audio mode: {status.duplexMode}</p>
        <p>Recovery: {status.recovery}</p>
        <p>Last error: {status.lastError || "None"}</p>
      </details>
    </aside>
  );
}

function DeviceSelect({
  value,
  devices,
  fallback,
  onChange,
}: {
  value: string | number;
  devices: VoiceDaemonSnapshot["inputDevices"];
  fallback: string;
  onChange: (value: string | number) => void;
}) {
  return (
    <select
      value={value}
      disabled={devices.length === 0}
      onChange={(event) => {
        const selected = devices.find(
          (device) => String(device.id) === event.target.value,
        );
        if (selected) onChange(selected.id);
      }}
    >
      {devices.length === 0 ? <option value="">{fallback}</option> : null}
      {devices.map((device) => (
        <option key={device.id} value={device.id}>
          {device.label}
        </option>
      ))}
    </select>
  );
}

function Health({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt>{label}</dt>
      <dd>{value}</dd>
    </div>
  );
}
