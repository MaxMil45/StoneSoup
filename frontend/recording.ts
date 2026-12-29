export const MAX_RECORDING_BYTES = 32 * 1024 * 1024;

/**
 * Decode a base64-encoded recording without using fetch("data:..."), which connect-src 'none' blocks.
 */
export function decodeBase64(text: string): ArrayBuffer {
  const cleaned = text.replace(/\s+/g, "");
  if (!cleaned) throw Error("Empty recording");
  const binary = atob(cleaned);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
  return bytes.buffer;
}

function abortError() {
  return new DOMException("Recording load cancelled", "AbortError");
}

export function isAbortError(error: unknown) {
  return error instanceof DOMException && error.name === "AbortError";
}

/**
 * Stream a Response body while enforcing an exact byte cap.
 * Accepts exactly `maxBytes`, cancels the stream on the first excess byte,
 * handles responses without Content-Length, and respects an AbortSignal.
 */
export async function readBoundedResponse(
  response: Response,
  maxBytes = MAX_RECORDING_BYTES,
  signal?: AbortSignal,
): Promise<ArrayBuffer> {
  if (signal?.aborted) {
    await response.body?.cancel().catch(() => {});
    throw abortError();
  }
  const lengthHeader = response.headers.get("content-length");
  if (lengthHeader !== null && /^\s*\d+\s*$/.test(lengthHeader)) {
    const declared = Number(lengthHeader);
    if (Number.isFinite(declared) && declared > maxBytes) {
      await response.body?.cancel().catch(() => {});
      throw Error("32 MiB maximum");
    }
  }
  if (!response.body) {
    const buf = await response.arrayBuffer();
    if (signal?.aborted) throw abortError();
    if (buf.byteLength > maxBytes) throw Error("32 MiB maximum");
    return buf;
  }
  const reader = response.body.getReader();
  const onAbort = () => {
    void reader.cancel().catch(() => {});
  };
  signal?.addEventListener("abort", onAbort, { once: true });
  const chunks: Uint8Array[] = [];
  let total = 0;
  try {
    while (true) {
      if (signal?.aborted) {
        await reader.cancel().catch(() => {});
        throw abortError();
      }
      const { done, value } = await reader.read();
      if (done) break;
      if (signal?.aborted) {
        await reader.cancel().catch(() => {});
        throw abortError();
      }
      if (!value || value.byteLength === 0) continue;
      total += value.byteLength;
      if (total > maxBytes) {
        await reader.cancel().catch(() => {});
        throw Error("32 MiB maximum");
      }
      chunks.push(value);
    }
  } finally {
    signal?.removeEventListener("abort", onAbort);
    reader.releaseLock();
  }
  if (signal?.aborted) throw abortError();
  if (chunks.length === 1 && chunks[0].byteOffset === 0 && chunks[0].byteLength === chunks[0].buffer.byteLength)
    return chunks[0].buffer as ArrayBuffer;
  const combined = new Uint8Array(total);
  let offset = 0;
  for (const chunk of chunks) {
    combined.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return combined.buffer;
}

/**
 * Coordinates in-flight recording loads so a newer file/sample/live switch
 * cancels any previous download and a stale completion can never overwrite it.
 */
export class SessionLoadGuard {
  private seq = 0;
  private controller: AbortController | undefined;

  begin() {
    this.controller?.abort();
    const token = ++this.seq;
    const controller = new AbortController();
    this.controller = controller;
    return { token, signal: controller.signal };
  }

  cancel() {
    this.seq++;
    this.controller?.abort();
    this.controller = undefined;
  }

  isCurrent(token: number) {
    return token === this.seq && !this.controller?.signal.aborted;
  }

  finish(token: number) {
    if (token === this.seq) this.controller = undefined;
  }

  get active() {
    return this.controller !== undefined && !this.controller.signal.aborted;
  }
}

/**
 * Tracks skipped live frames and surfaces decode failure reasons cleanly,
 * clearing the error state as soon as a valid packet arrives.
 */
export class LiveDecodeTracker {
  skipped = 0;
  consecutiveErrors = 0;
  lastReason = "";

  reset() {
    this.skipped = 0;
    this.consecutiveErrors = 0;
    this.lastReason = "";
  }

  recordError(error: unknown) {
    this.skipped++;
    this.consecutiveErrors++;
    const reason = error instanceof Error && error.message ? error.message : String(error);
    this.lastReason = reason;
    return this.skipped === 1
      ? `Skipped 1 invalid frame · ${reason}`
      : `Skipped ${this.skipped} invalid frames · latest: ${reason}`;
  }

  recordValid() {
    const recovered = this.consecutiveErrors > 0;
    this.consecutiveErrors = 0;
    return recovered;
  }
}
