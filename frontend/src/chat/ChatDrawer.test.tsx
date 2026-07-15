// @vitest-environment jsdom
/* eslint-disable @typescript-eslint/no-unsafe-assignment, @typescript-eslint/no-unsafe-call, @typescript-eslint/no-unsafe-member-access, @typescript-eslint/require-await, @typescript-eslint/unbound-method */
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useRef } from "react";

import { ChatDrawer } from "./ChatDrawer";
import type { ChatServiceContract } from "./chat.service";
import type { ChatHealth, ChatResult } from "./chat.types";
import { useChat } from "./useChat";

afterEach(() => cleanup());

const connected: ChatHealth = {
  connection: "CONNECTED",
  runtimeLabel: "qwen-test",
};

function service(
  send: ChatServiceContract["send"] = vi.fn(async (): Promise<ChatResult> => ({
    provider: "local",
    text: "Ready.",
  })),
  health: ChatHealth = connected,
): ChatServiceContract {
  return { checkHealth: vi.fn(async () => health), send };
}

function Harness({ chatService }: { chatService: ChatServiceContract }) {
  const chat = useChat(chatService);
  const opener = useRef<HTMLButtonElement>(null);
  return (
    <>
      <main className="shell" data-testid="dashboard-shell">
        <h1>Agent orchestration starts here</h1>
        <button ref={opener} type="button" onClick={() => chat.open()}>
          Open OMAI Chat
        </button>
      </main>
      <ChatDrawer chat={chat} openerRef={opener} />
    </>
  );
}

async function openDrawer(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByRole("button", { name: "Open OMAI Chat" }));
  return screen.getByRole("dialog", { name: "OMAI Chat" });
}

describe("ChatDrawer", () => {
  it("starts closed, overlays without unmounting the dashboard, and closes from its controls", async () => {
    const user = userEvent.setup();
    render(<Harness chatService={service()} />);
    const dashboard = screen.getByTestId("dashboard-shell");
    expect(screen.queryByRole("dialog", { name: "OMAI Chat" })).toBeNull();
    const drawer = await openDrawer(user);
    expect(drawer.className).toContain("chat-drawer");
    expect(screen.getByText("Agent orchestration starts here")).toBeTruthy();
    expect(screen.getByTestId("dashboard-shell")).toBe(dashboard);
    await user.click(screen.getByRole("button", { name: "Close OMAI Chat" }));
    expect(screen.queryByRole("dialog", { name: "OMAI Chat" })).toBeNull();
  });

  it("supports Escape, backdrop close, focus restoration, and session-preserving reopen", async () => {
    const user = userEvent.setup();
    render(<Harness chatService={service()} />);
    const opener = screen.getByRole("button", { name: "Open OMAI Chat" });
    await openDrawer(user);
    await user.type(screen.getByLabelText("Message OMAI"), "preserved draft");
    fireEvent.keyDown(document, { key: "Escape" });
    expect(document.activeElement).toBe(opener);
    await openDrawer(user);
    expect(
      screen.getByLabelText<HTMLTextAreaElement>("Message OMAI").value,
    ).toBe("preserved draft");
    await user.click(screen.getByTestId("chat-backdrop"));
    expect(screen.queryByRole("dialog", { name: "OMAI Chat" })).toBeNull();
  });

  it("rejects empty input, preserves Shift+Enter, and submits with Enter", async () => {
    const send = vi.fn(async (): Promise<ChatResult> => ({
      provider: "local",
      text: "Answer",
    }));
    const user = userEvent.setup();
    render(<Harness chatService={service(send)} />);
    await openDrawer(user);
    const input = screen.getByLabelText("Message OMAI");
    expect(
      screen.getByRole<HTMLButtonElement>("button", { name: "Send" }).disabled,
    ).toBe(true);
    await user.type(input, "line one{shift>}{enter}{/shift}line two");
    expect((input as HTMLTextAreaElement).value).toContain("\n");
    await user.type(input, "{enter}");
    await waitFor(() => expect(send).toHaveBeenCalledTimes(1));
    expect(await screen.findByText("Answer")).toBeTruthy();
  });

  it("renders pending and ordered streaming chunks in one assistant message", async () => {
    let release: (() => void) | undefined;
    const send = vi.fn(async (_request, onChunk): Promise<ChatResult> => {
      onChunk({
        request_id: _request.requestId,
        runtime: "ollama",
        model_id: "qwen",
        sequence: 0,
        text: "Hello ",
        done: false,
        finish_reason: null,
        error: null,
      });
      await new Promise<void>((resolve) => {
        release = resolve;
      });
      onChunk({
        request_id: _request.requestId,
        runtime: "ollama",
        model_id: "qwen",
        sequence: 1,
        text: "world",
        done: true,
        finish_reason: "stop",
        error: null,
      });
      return { provider: "local", text: "Hello world" };
    });
    const user = userEvent.setup();
    render(<Harness chatService={service(send)} />);
    await openDrawer(user);
    await user.type(screen.getByLabelText("Message OMAI"), "Stream it{enter}");
    expect(await screen.findByText(/^Hello\s*$/)).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Stop generation" }),
    ).toBeTruthy();
    release?.();
    expect(await screen.findByText("Hello world")).toBeTruthy();
    expect(document.querySelectorAll(".chat-message--assistant")).toHaveLength(
      1,
    );
  });

  it("cancels an active request and marks it without duplicate execution", async () => {
    const send = vi.fn(
      (_request, _onChunk, signal) =>
        new Promise<ChatResult>((_resolve, reject) => {
          signal.addEventListener(
            "abort",
            () => reject(new DOMException("aborted", "AbortError")),
            { once: true },
          );
        }),
    );
    const user = userEvent.setup();
    render(<Harness chatService={service(send)} />);
    await openDrawer(user);
    await user.type(screen.getByLabelText("Message OMAI"), "Cancel me{enter}");
    await user.click(
      await screen.findByRole("button", { name: "Stop generation" }),
    );
    expect(await screen.findByText("Generation cancelled.")).toBeTruthy();
    expect(send).toHaveBeenCalledTimes(1);
  });

  it("shows degraded recovery and reconnects through the health client", async () => {
    const checkHealth = vi
      .fn<ChatServiceContract["checkHealth"]>()
      .mockResolvedValueOnce({ connection: "DEGRADED", runtimeLabel: null })
      .mockResolvedValueOnce(connected);
    const chatService = { checkHealth, send: service().send };
    const user = userEvent.setup();
    render(<Harness chatService={chatService} />);
    await openDrawer(user);
    expect(await screen.findByText("AI service degraded")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Reconnect" }));
    await waitFor(() =>
      expect(screen.queryByText("AI service degraded")).toBeNull(),
    );
    expect(checkHealth).toHaveBeenCalledTimes(2);
  });

  it("enters Sandbox Mode without fabricating a response and preserves one unsent message", async () => {
    const chatService = service(undefined, {
      connection: "DISCONNECTED",
      runtimeLabel: null,
    });
    const user = userEvent.setup();
    render(<Harness chatService={chatService} />);
    await openDrawer(user);
    expect(await screen.findByText("Sandbox Mode")).toBeTruthy();
    await user.type(screen.getByLabelText("Message OMAI"), "keep this");
    fireEvent.keyDown(screen.getByLabelText("Message OMAI"), { key: "Enter" });
    expect(
      await screen.findByText("One message is preserved for retry."),
    ).toBeTruthy();
    expect(chatService.send).not.toHaveBeenCalled();
    expect(document.querySelectorAll(".chat-message--assistant")).toHaveLength(
      0,
    );
  });
});
