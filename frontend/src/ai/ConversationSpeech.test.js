import { describe, expect, it, vi } from "vitest";

import {
  firstSpeakableSegment,
  prepareSpokenText,
  speakingSpeedFor,
  SpeechQueue,
} from "./ConversationSpeech";

describe("conversation speech", () => {
  it("summarizes code instead of reading it", () => {
    const result = prepareSpokenText(
      "Use this:\n```js\nconsole.log('secret')\n```",
    );
    expect(result).not.toContain("console.log");
    expect(result).toContain("displayed the code");
  });

  it("removes markdown, URLs, logs and chooses adaptive speed", () => {
    expect(prepareSpokenText("## Result\n- Open https://example.com")).toBe(
      "Result Open a link",
    );
    expect(speakingSpeedFor("teach this step by step")).toBeLessThan(1);
    expect(speakingSpeedFor("quick short answer")).toBeGreaterThan(1);
  });

  it("starts speech at a stable boundary", () => {
    expect(
      firstSpeakableSegment("This is a complete first sentence. More follows."),
    ).toBe("This is a complete first sentence.");
  });

  it("serializes speech and cancels queued generations", async () => {
    /** @type {string[]} */
    const spoken = [];
    const queue = new SpeechQueue((text) => {
      spoken.push(text);
    });
    await queue.enqueue("one");
    const pending = queue.enqueue("two");
    queue.cancel();
    await pending;
    expect(spoken).toEqual(["one"]);
    expect(vi.isMockFunction(queue.speak)).toBe(false);
  });
});
