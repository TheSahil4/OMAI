import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import {
  ChatService,
  normalizeChatError,
  type ChatServiceContract,
} from "./chat.service";
import type {
  ChatConnectionState,
  ChatMessage,
  ChatStreamChunk,
} from "./chat.types";

const MAX_INPUT_LENGTH = 8_000;

interface ActiveRequest {
  requestId: string;
  assistantId: string;
  controller: AbortController;
}

export interface ChatController {
  messages: ChatMessage[];
  input: string;
  isOpen: boolean;
  isActive: boolean;
  connection: ChatConnectionState;
  runtimeLabel: string | null;
  reconnecting: boolean;
  userError: string | null;
  queuedUnsent: string | null;
  unreadCount: number;
  maxInputLength: number;
  setInput(this: void, value: string): void;
  open(this: void): void;
  close(this: void): void;
  sendMessage(
    this: void,
    text?: string,
    source?: "control-plane-chat" | "voice-chat",
    onText?: (text: string) => void,
  ): Promise<string | null>;
  cancel(this: void): void;
  reconnect(this: void): Promise<void>;
  retry(this: void, messageId: string): Promise<void>;
}

const updateMessage = (
  messages: ChatMessage[],
  id: string,
  update: Partial<ChatMessage>,
): ChatMessage[] =>
  messages.map((message) =>
    message.id === id ? { ...message, ...update } : message,
  );

export function useChat(serviceOverride?: ChatServiceContract): ChatController {
  const service = useMemo(
    () => serviceOverride ?? new ChatService(),
    [serviceOverride],
  );
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [isOpen, setIsOpen] = useState(false);
  const [connection, setConnection] =
    useState<ChatConnectionState>("CONNECTING");
  const [runtimeLabel, setRuntimeLabel] = useState<string | null>(null);
  const [reconnecting, setReconnecting] = useState(false);
  const [userError, setUserError] = useState<string | null>(null);
  const [queuedUnsent, setQueuedUnsent] = useState<string | null>(null);
  const [unreadCount, setUnreadCount] = useState(0);
  const [activeRequestId, setActiveRequestId] = useState<string | null>(null);
  const activeRef = useRef<ActiveRequest | null>(null);
  const openRef = useRef(false);
  const messagesRef = useRef<ChatMessage[]>([]);

  useEffect(() => {
    messagesRef.current = messages;
  }, [messages]);
  useEffect(() => {
    openRef.current = isOpen;
  }, [isOpen]);

  const applyHealth = useCallback(
    async (state: "CONNECTING" | "RECONNECTING") => {
      setConnection(state);
      const controller = new AbortController();
      try {
        const health = await service.checkHealth(controller.signal);
        setConnection(
          health.connection === "DISCONNECTED" ? "SANDBOX" : health.connection,
        );
        setRuntimeLabel(health.runtimeLabel);
        if (health.connection === "CONNECTED") setUserError(null);
      } catch {
        setConnection("SANDBOX");
        setRuntimeLabel(null);
      }
    },
    [service],
  );

  useEffect(() => {
    const controller = new AbortController();
    void service
      .checkHealth(controller.signal)
      .then((health) => {
        setConnection(
          health.connection === "DISCONNECTED" ? "SANDBOX" : health.connection,
        );
        setRuntimeLabel(health.runtimeLabel);
      })
      .catch(() => setConnection("SANDBOX"));
    return () => {
      controller.abort();
      activeRef.current?.controller.abort();
    };
  }, [service]);

  const cancel = useCallback(() => {
    const active = activeRef.current;
    if (active === null) return;
    active.controller.abort();
  }, []);

  const sendMessage = useCallback(
    async (
      textOverride?: string,
      source: "control-plane-chat" | "voice-chat" = "control-plane-chat",
      onText?: (text: string) => void,
    ) => {
      const text = (textOverride ?? input).trim();
      if (!text || text.length > MAX_INPUT_LENGTH || activeRef.current !== null)
        return null;
      if (
        connection === "SANDBOX" ||
        connection === "DISCONNECTED" ||
        connection === "CONNECTING"
      ) {
        setQueuedUnsent(text);
        setUserError(
          "AI responses are unavailable. Your message is preserved for retry.",
        );
        return null;
      }

      const requestId = crypto.randomUUID();
      const userId = crypto.randomUUID();
      const assistantId = crypto.randomUUID();
      const createdAt = new Date().toISOString();
      const userMessage: ChatMessage = {
        id: userId,
        role: "user",
        content: text,
        createdAt,
        status: "complete",
        requestId,
      };
      const assistantMessage: ChatMessage = {
        id: assistantId,
        role: "assistant",
        content: "",
        createdAt,
        status: "pending",
        requestId,
      };
      const context = [...messagesRef.current, userMessage]
        .filter(
          (message) => message.role !== "system" && message.status !== "failed",
        )
        .slice(source === "voice-chat" ? -6 : -20)
        .map(({ role, content }) => ({ role, content }));
      const controller = new AbortController();
      activeRef.current = { requestId, assistantId, controller };
      setActiveRequestId(requestId);
      setMessages((current) => [...current, userMessage, assistantMessage]);
      setInput("");
      setQueuedUnsent(null);
      setUserError(null);

      try {
        const result = await service.send(
          {
            requestId,
            messages: context,
            stream: true,
            metadata: { source },
          },
          (chunk: ChatStreamChunk) => {
            if (activeRef.current?.requestId !== requestId) return;
            if (chunk.text) onText?.(chunk.text);
            setMessages((current) =>
              updateMessage(current, assistantId, {
                content: `${current.find((message) => message.id === assistantId)?.content ?? ""}${chunk.text}`,
                status: chunk.done ? "complete" : "streaming",
              }),
            );
          },
          controller.signal,
        );
        if (activeRef.current?.requestId !== requestId) return null;
        setMessages((current) => {
          const existing = current.find(
            (message) => message.id === assistantId,
          );
          return updateMessage(current, assistantId, {
            content: existing?.content || result.text,
            status: "complete",
          });
        });
        if (!openRef.current) setUnreadCount((count) => count + 1);
        setConnection("CONNECTED");
        return result.text;
      } catch (error) {
        if (activeRef.current?.requestId !== requestId) return null;
        const normalized = normalizeChatError(error);
        const cancelled =
          controller.signal.aborted || normalized.code === "REQUEST_CANCELLED";
        setMessages((current) =>
          updateMessage(current, assistantId, {
            status: cancelled ? "cancelled" : "failed",
            errorCode: normalized.code,
          }),
        );
        if (!cancelled) {
          setInput((current) => current || text);
          setUserError(normalized.message);
        }
        if (
          normalized.code === "CONNECTION_FAILED" ||
          normalized.code === "STREAM_INTERRUPTED"
        ) {
          setConnection("SANDBOX");
        } else if (
          normalized.code === "RUNTIME_UNAVAILABLE" ||
          normalized.code === "QUEUE_FULL"
        ) {
          setConnection("DEGRADED");
        }
      } finally {
        if (activeRef.current?.requestId === requestId) {
          activeRef.current = null;
          setActiveRequestId(null);
        }
      }
      return null;
    },
    [connection, input, service],
  );

  const reconnect = useCallback(async () => {
    if (reconnecting) return;
    setReconnecting(true);
    try {
      await applyHealth("RECONNECTING");
    } finally {
      setReconnecting(false);
    }
  }, [applyHealth, reconnecting]);

  const retry = useCallback(
    async (messageId: string) => {
      const failedIndex = messagesRef.current.findIndex(
        (message) => message.id === messageId,
      );
      if (failedIndex < 1) return;
      const source = [...messagesRef.current.slice(0, failedIndex)]
        .reverse()
        .find((message) => message.role === "user");
      if (source) await sendMessage(source.content);
    },
    [sendMessage],
  );

  const open = useCallback(() => {
    setIsOpen(true);
    setUnreadCount(0);
  }, []);
  const close = useCallback(() => {
    cancel();
    setIsOpen(false);
  }, [cancel]);

  return {
    messages,
    input,
    isOpen,
    isActive: activeRequestId !== null,
    connection,
    runtimeLabel,
    reconnecting,
    userError,
    queuedUnsent,
    unreadCount,
    maxInputLength: MAX_INPUT_LENGTH,
    setInput,
    open,
    close,
    sendMessage,
    cancel,
    reconnect,
    retry,
  };
}
