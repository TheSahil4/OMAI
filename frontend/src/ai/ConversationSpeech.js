const CODE_BLOCK = /```[\s\S]*?```/g;
const STACK_OR_LOG =
  /^\s*(?:at\s+\S+\s*\(|Traceback|\w+(?:Error|Exception):|\[[A-Z]+\]).*$/gm;
const MARKDOWN = /(?:^|\n)#{1,6}\s+|[*_`]|^\s*[-+]\s+/gm;
const URL = /https?:\/\/\S+/gi;

/** @param {string} text */
export function speakingSpeedFor(text) {
  if (/\b(tutorial|teach|step by step|explain carefully)\b/i.test(text))
    return 0.94;
  if (/\b(quick|brief|casual|short answer)\b/i.test(text)) return 1.08;
  return 1;
}

/** @param {string} text */
export function prepareSpokenText(text) {
  let containedCode = false;
  const cleaned = text
    .replace(CODE_BLOCK, () => {
      containedCode = true;
      return " ";
    })
    .replace(STACK_OR_LOG, " ")
    .replace(URL, "a link")
    .replace(MARKDOWN, " ")
    .replace(/\s+/g, " ")
    .trim();
  const suffix = containedCode
    ? " I displayed the code in the conversation instead of reading it aloud."
    : "";
  return `${cleaned}${suffix}`.trim();
}

/** @param {string} text */
export function firstSpeakableSegment(text) {
  const sentence = text.match(/^(.{20,180}?[.!?])(?:\s|$)/s)?.[1];
  if (sentence) return sentence;
  if (text.length < 36) return "";
  const candidate = text.slice(0, 44);
  const boundary = Math.max(
    candidate.lastIndexOf(", "),
    candidate.lastIndexOf("; "),
    candidate.lastIndexOf(" "),
  );
  return boundary >= 28 ? candidate.slice(0, boundary).trim() : "";
}

export class SpeechQueue {
  /** @param {(text: string) => Promise<void> | void} speak */
  constructor(speak) {
    this.speak = speak;
    /** @type {Promise<void>} */
    this.tail = Promise.resolve();
    this.generation = 0;
  }

  /** @param {string} text */
  enqueue(text) {
    const generation = this.generation;
    this.tail = this.tail.then(() => {
      if (generation !== this.generation) return undefined;
      return Promise.resolve(this.speak(text));
    });
    return this.tail;
  }

  cancel() {
    this.generation += 1;
    this.tail = Promise.resolve();
  }
}
