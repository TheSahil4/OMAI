export type VoiceOrbState =
  | "offline"
  | "starting"
  | "idle"
  | "listening"
  | "processing"
  | "speaking"
  | "interrupted"
  | "error";

export function VoiceOrb({
  state,
  label,
}: {
  state: VoiceOrbState;
  label: string;
}) {
  return (
    <div
      className="voice-orb"
      data-state={state}
      data-testid="voice-orb"
      role="img"
      aria-label={label}
    >
      <span className="voice-orb__halo" />
      <span className="voice-orb__ring voice-orb__ring--outer" />
      <span className="voice-orb__ring voice-orb__ring--inner" />
      <span className="voice-orb__core">
        <span />
        <span />
        <span />
        <span />
        <span />
      </span>
    </div>
  );
}
