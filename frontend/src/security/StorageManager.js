/** Authenticated AES-256-GCM storage primitives backed by Web Crypto. */

const ALGORITHM = "AES-GCM";
const KEY_BYTES = 32;
const IV_BYTES = 12;
const ADDITIONAL_DATA = new TextEncoder().encode("OMAI_STORAGE_V1");

export const PENDING_STORAGE_ACCESS = Object.freeze({
  state: "PENDING_STORAGE_ACCESS",
});

/** @typedef {{version: 1, algorithm: "AES-GCM", iv: string, ciphertext: string}} EncryptedEnvelope */

/** @param {unknown} data @param {CryptoKey | ArrayBuffer | ArrayBufferView} key */
export async function encryptData(data, key) {
  const cryptoProvider = getCryptoProvider();
  if (cryptoProvider === null) return PENDING_STORAGE_ACCESS;
  try {
    const cryptoKey = await normalizeKey(cryptoProvider.subtle, key, [
      "encrypt",
    ]);
    const iv = cryptoProvider.getRandomValues(new Uint8Array(IV_BYTES));
    const plaintext = new TextEncoder().encode(JSON.stringify(data));
    const ciphertext = await cryptoProvider.subtle.encrypt(
      { name: ALGORITHM, iv, additionalData: ADDITIONAL_DATA, tagLength: 128 },
      cryptoKey,
      plaintext,
    );
    return {
      version: /** @type {const} */ (1),
      algorithm: /** @type {const} */ ("AES-GCM"),
      iv: toBase64Url(iv),
      ciphertext: toBase64Url(new Uint8Array(ciphertext)),
    };
  } catch (error) {
    if (isUnavailableError(error)) return PENDING_STORAGE_ACCESS;
    throw error;
  }
}

/** @param {EncryptedEnvelope} data @param {CryptoKey | ArrayBuffer | ArrayBufferView} key */
export async function decryptData(data, key) {
  const cryptoProvider = getCryptoProvider();
  if (cryptoProvider === null) return PENDING_STORAGE_ACCESS;
  assertEnvelope(data);
  try {
    const cryptoKey = await normalizeKey(cryptoProvider.subtle, key, [
      "decrypt",
    ]);
    const plaintext = await cryptoProvider.subtle.decrypt(
      {
        name: ALGORITHM,
        iv: fromBase64Url(data.iv),
        additionalData: ADDITIONAL_DATA,
        tagLength: 128,
      },
      cryptoKey,
      fromBase64Url(data.ciphertext),
    );
    // JSON.parse is typed as any; this function intentionally exposes it as unknown.
    // eslint-disable-next-line @typescript-eslint/no-unsafe-return
    return JSON.parse(new TextDecoder().decode(plaintext));
  } catch (error) {
    if (isUnavailableError(error)) return PENDING_STORAGE_ACCESS;
    throw error;
  }
}

/** @returns {Crypto | null} */
function getCryptoProvider() {
  const provider = globalThis.crypto;
  return provider?.subtle && typeof provider.getRandomValues === "function"
    ? provider
    : null;
}

/** @param {SubtleCrypto} subtle @param {CryptoKey | ArrayBuffer | ArrayBufferView} key @param {KeyUsage[]} usages */
async function normalizeKey(subtle, key, usages) {
  if (key instanceof CryptoKey) {
    if (key.algorithm.name !== ALGORITHM)
      throw new TypeError("CryptoKey must use AES-GCM");
    if (usages.some((usage) => !key.usages.includes(usage)))
      throw new TypeError("CryptoKey usage is not permitted");
    return key;
  }
  const bytes =
    key instanceof ArrayBuffer
      ? new Uint8Array(key)
      : new Uint8Array(key.buffer, key.byteOffset, key.byteLength);
  if (bytes.byteLength !== KEY_BYTES)
    throw new TypeError("AES-256 keys must contain exactly 32 bytes");
  return subtle.importKey("raw", bytes, { name: ALGORITHM }, false, usages);
}

/** @param {unknown} data */
function assertEnvelope(data) {
  if (
    typeof data !== "object" ||
    data === null ||
    !("version" in data) ||
    data.version !== 1 ||
    !("algorithm" in data) ||
    data.algorithm !== ALGORITHM ||
    !("iv" in data) ||
    typeof data.iv !== "string" ||
    !("ciphertext" in data) ||
    typeof data.ciphertext !== "string"
  )
    throw new TypeError("Invalid encrypted storage envelope");
}

/** @param {unknown} error */
function isUnavailableError(error) {
  return (
    error instanceof DOMException &&
    ["NotAllowedError", "SecurityError", "InvalidStateError"].includes(
      error.name,
    )
  );
}

/** @param {Uint8Array} bytes */
function toBase64Url(bytes) {
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary)
    .replaceAll("+", "-")
    .replaceAll("/", "_")
    .replace(/=+$/u, "");
}

/** @param {string} value */
function fromBase64Url(value) {
  const normalized = value.replaceAll("-", "+").replaceAll("_", "/");
  const binary = atob(
    normalized.padEnd(Math.ceil(normalized.length / 4) * 4, "="),
  );
  return Uint8Array.from(binary, (character) => character.charCodeAt(0));
}
