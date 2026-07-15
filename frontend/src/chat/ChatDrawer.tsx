import { useEffect, useRef, type KeyboardEvent, type RefObject } from "react";
import { createPortal } from "react-dom";

import type { ChatController } from "./useChat";

interface ChatDrawerProps {
  chat: ChatController;
  openerRef: RefObject<HTMLButtonElement | null>;
}

const focusableSelector =
  "button:not([disabled]), textarea:not([disabled]), [href], [tabindex]:not([tabindex='-1'])";

export function ChatDrawer({ chat, openerRef }: ChatDrawerProps) {
  const dialogRef = useRef<HTMLElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const closeDrawer = chat.close;

  useEffect(() => {
    if (!chat.isOpen) return;
    const dialog = dialogRef.current;
    const opener = openerRef.current;
    const dashboard = document.querySelector<HTMLElement>(".shell");
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    if (dashboard) dashboard.inert = true;
    closeRef.current?.focus();

    const onKeyDown = (event: globalThis.KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        closeDrawer();
        return;
      }
      if (event.key !== "Tab" || dialog === null) return;
      const focusable = [
        ...dialog.querySelectorAll<HTMLElement>(focusableSelector),
      ];
      if (focusable.length === 0) return;
      const first = focusable[0];
      const last = focusable.at(-1);
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last?.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first?.focus();
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      document.body.style.overflow = previousOverflow;
      if (dashboard) dashboard.inert = false;
      opener?.focus();
    };
  }, [chat.isOpen, closeDrawer, openerRef]);

  useEffect(() => {
    const list = listRef.current;
    if (list === null || !chat.isOpen) return;
    const nearBottom =
      list.scrollHeight - list.scrollTop - list.clientHeight < 120;
    if (nearBottom) list.scrollTop = list.scrollHeight;
  }, [chat.isOpen, chat.messages]);

  const onComposerKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      void chat.sendMessage();
    }
  };

  const degraded = chat.connection === "DEGRADED";
  const sandbox =
    chat.connection === "SANDBOX" || chat.connection === "DISCONNECTED";
  const sendDisabled =
    !chat.input.trim() ||
    chat.input.length > chat.maxInputLength ||
    chat.isActive ||
    sandbox;

  return createPortal(
    <div
      className="chat-layer"
      data-open={chat.isOpen}
      aria-hidden={!chat.isOpen}
    >
      <button
        className="chat-backdrop"
        data-testid="chat-backdrop"
        type="button"
        aria-label="Dismiss chat backdrop"
        tabIndex={chat.isOpen ? 0 : -1}
        onClick={() => {
          if (!chat.isActive) chat.close();
        }}
      />
      <aside
        id="omai-chat-drawer"
        ref={dialogRef}
        className="chat-drawer"
        role="dialog"
        aria-modal="true"
        aria-labelledby="chat-title"
        data-testid="chat-drawer"
      >
        <header className="chat-header">
          <div>
            <p className="chat-kicker">OMAI CONTROL PLANE</p>
            <h2 id="chat-title">OMAI Chat</h2>
            <div
              className="chat-connection"
              data-state={chat.connection.toLowerCase()}
            >
              <span aria-hidden="true" />
              {chat.connection === "CONNECTED"
                ? (chat.runtimeLabel ?? "Connected")
                : chat.connection}
            </div>
          </div>
          <button
            ref={closeRef}
            className="chat-icon-button"
            type="button"
            aria-label="Close OMAI Chat"
            onClick={() => chat.close()}
          >
            <span aria-hidden="true">×</span>
          </button>
        </header>

        {sandbox ? (
          <section className="chat-notice chat-notice--sandbox" role="status">
            <strong>Sandbox Mode</strong>
            <span>
              AI responses are temporarily unavailable. No offline response will
              be generated.
            </span>
            <button
              type="button"
              onClick={() => void chat.reconnect()}
              disabled={chat.reconnecting}
            >
              {chat.reconnecting ? "Reconnecting…" : "Reconnect"}
            </button>
          </section>
        ) : null}
        {degraded ? (
          <section className="chat-notice" role="status">
            <strong>AI service degraded</strong>
            <span>Your conversation is preserved while runtimes recover.</span>
            <button
              type="button"
              onClick={() => void chat.reconnect()}
              disabled={chat.reconnecting}
            >
              {chat.reconnecting ? "Reconnecting…" : "Reconnect"}
            </button>
          </section>
        ) : null}

        <div
          ref={listRef}
          className="chat-messages"
          aria-live="polite"
          aria-label="Chat messages"
        >
          {chat.messages.length === 0 ? (
            <div className="chat-empty">
              <span aria-hidden="true">◇</span>
              <strong>Ready when your runtime is.</strong>
              <p>
                Ask OMAI about your agents, code, or control-plane workflows.
              </p>
            </div>
          ) : (
            chat.messages.map((message) => (
              <article
                key={message.id}
                className={`chat-message chat-message--${message.role}`}
                data-status={message.status}
              >
                <div className="chat-message__meta">
                  <strong>
                    {message.role === "assistant"
                      ? "OMAI"
                      : message.role === "user"
                        ? "You"
                        : "System"}
                  </strong>
                  <span>
                    {new Date(message.createdAt).toLocaleTimeString([], {
                      hour: "2-digit",
                      minute: "2-digit",
                    })}
                  </span>
                </div>
                {message.content ? <pre>{message.content}</pre> : null}
                {message.status === "pending" ? (
                  <span className="chat-thinking" role="status">
                    {chat.runtimeLabel === "Preparing local model"
                      ? "Initializing local model…"
                      : "Thinking…"}
                  </span>
                ) : null}
                {message.status === "streaming" ? (
                  <span className="sr-only">Response streaming</span>
                ) : null}
                {message.status === "cancelled" ? (
                  <span className="chat-message__error">
                    Generation cancelled.
                  </span>
                ) : null}
                {message.status === "failed" ? (
                  <div className="chat-message__failure">
                    <span className="chat-message__error">
                      Response failed ({message.errorCode ?? "UNKNOWN_ERROR"}).
                    </span>
                    <button
                      type="button"
                      onClick={() => void chat.retry(message.id)}
                      disabled={chat.isActive || sandbox}
                    >
                      Retry
                    </button>
                  </div>
                ) : null}
                {message.content ? (
                  <button
                    className="chat-copy"
                    type="button"
                    onClick={() =>
                      void navigator.clipboard?.writeText(message.content)
                    }
                  >
                    Copy
                  </button>
                ) : null}
              </article>
            ))
          )}
        </div>

        <footer className="chat-composer">
          {chat.userError ? (
            <p className="chat-error" role="alert">
              {chat.userError}
            </p>
          ) : null}
          {chat.queuedUnsent ? (
            <p className="chat-queued" role="status">
              One message is preserved for retry.
            </p>
          ) : null}
          <label htmlFor="chat-input" className="sr-only">
            Message OMAI
          </label>
          <textarea
            id="chat-input"
            value={chat.input}
            rows={3}
            maxLength={chat.maxInputLength}
            placeholder={
              sandbox ? "Reconnect to send a message" : "Message OMAI…"
            }
            onChange={(event) => chat.setInput(event.target.value)}
            onKeyDown={onComposerKeyDown}
          />
          <div className="chat-composer__actions">
            <span>
              {chat.input.length}/{chat.maxInputLength}
            </span>
            {chat.isActive ? (
              <button
                className="chat-stop"
                type="button"
                onClick={() => chat.cancel()}
              >
                Stop generation
              </button>
            ) : (
              <button
                className="chat-send"
                type="button"
                disabled={sendDisabled}
                onClick={() => void chat.sendMessage()}
              >
                Send
              </button>
            )}
          </div>
        </footer>
      </aside>
    </div>,
    document.body,
  );
}
