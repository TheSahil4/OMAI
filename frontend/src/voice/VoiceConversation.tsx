import { useEffect, useRef } from "react";

interface VoiceConversationProps {
  finalTranscript: string;
  partialTranscript: string;
  assistantResponse: string;
  cleared: boolean;
}

export function VoiceConversation({
  finalTranscript,
  partialTranscript,
  assistantResponse,
  cleared,
}: VoiceConversationProps) {
  const endRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    endRef.current?.scrollIntoView?.({
      behavior: "smooth",
      block: "nearest",
    });
  }, [assistantResponse, finalTranscript, partialTranscript]);

  const hasConversation =
    !cleared && (finalTranscript !== "" || assistantResponse !== "");

  return (
    <section
      className="voice-conversation"
      aria-label="Voice conversation"
      aria-live="polite"
    >
      {!hasConversation && partialTranscript === "" ? (
        <p className="voice-conversation__empty">
          Your conversation will appear here.
        </p>
      ) : null}
      {!cleared && finalTranscript ? (
        <article className="voice-message voice-message--user">
          <span>You</span>
          <p>{finalTranscript}</p>
        </article>
      ) : null}
      {partialTranscript ? (
        <article className="voice-message voice-message--partial">
          <span>Listening</span>
          <p>{partialTranscript}<span className="voice-caret">▍</span></p>
        </article>
      ) : null}
      {!cleared && assistantResponse ? (
        <article className="voice-message voice-message--assistant">
          <span>OMAI</span>
          <p>{assistantResponse}</p>
        </article>
      ) : null}
      <div ref={endRef} />
    </section>
  );
}
