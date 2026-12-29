import { describe, expect, it } from "vitest";
import { openSession } from "./frame.ts";
import {
  decodeBase64,
  isAbortError,
  LiveDecodeTracker,
  MAX_RECORDING_BYTES,
  readBoundedResponse,
  SessionLoadGuard,
} from "./recording.ts";
import { ss01, ssr1 } from "./testing.ts";

function chunkedResponse(chunks: Uint8Array[], headers?: HeadersInit) {
  let index = 0;
  let cancelled = false;
  let pulled = 0;
  const stream = new ReadableStream<Uint8Array>({
    pull(controller) {
      if (index >= chunks.length) {
        controller.close();
        return;
      }
      pulled++;
      controller.enqueue(chunks[index++]);
    },
    cancel() {
      cancelled = true;
    },
  });
  return {
    response: new Response(stream, { headers }),
    get cancelled() {
      return cancelled;
    },
    get pulled() {
      return pulled;
    },
  };
}

describe("readBoundedResponse", () => {
  it("loads a streamed response of exactly 32 MiB without Content-Length", async () => {
    const chunkSize = 4 * 1024 * 1024; // 8 chunks = exactly 32 MiB
    const chunks = Array.from({ length: 8 }, (_, i) => {
      const b = new Uint8Array(chunkSize);
      b[0] = i + 1;
      b[b.length - 1] = 0xff - i;
      return b;
    });
    const { response, cancelled } = chunkedResponse(chunks);
    const buf = await readBoundedResponse(response, MAX_RECORDING_BYTES);
    expect(cancelled).toBe(false);
    expect(buf.byteLength).toBe(MAX_RECORDING_BYTES);
    const view = new Uint8Array(buf);
    expect(view[0]).toBe(1);
    expect(view[view.length - 1]).toBe(0xf8);
  });

  it("cancels an oversized chunked response on the first excess byte without pulling more chunks", async () => {
    const chunkSize = 4 * 1024 * 1024;
    // 8 chunks = 32 MiB, 9th chunk is a single excess byte (+1), 10th chunk must never be pulled.
    const chunks = [
      ...Array.from({ length: 8 }, () => new Uint8Array(chunkSize)),
      new Uint8Array(1),
      new Uint8Array(chunkSize),
    ];
    const source = chunkedResponse(chunks);
    await expect(readBoundedResponse(source.response, MAX_RECORDING_BYTES)).rejects.toThrow("32 MiB maximum");
    expect(source.cancelled).toBe(true);
    expect(source.pulled).toBe(9);
  });

  it("rejects an oversized Content-Length header immediately before reading chunks", async () => {
    const source = chunkedResponse([new Uint8Array(16)], {
      "content-length": String(MAX_RECORDING_BYTES + 1),
    });
    await expect(readBoundedResponse(source.response, MAX_RECORDING_BYTES)).rejects.toThrow("32 MiB maximum");
    expect(source.cancelled).toBe(true);
    expect(source.pulled).toBe(0);
  });

  it("streams and decodes a valid SSR1 recording without Content-Length", async () => {
    const raw = ssr1([ss01(0, 0, [{ id: 1 }]), ss01(1, 0.05, [{ id: 1 }])]);
    const mid = Math.floor(raw.byteLength / 2);
    const { response } = chunkedResponse([raw.subarray(0, mid), raw.subarray(mid)]);
    const buf = await readBoundedResponse(response);
    const { frames } = openSession(buf);
    expect(frames).toHaveLength(2);
  });

  it("aborts an in-flight streamed download when its AbortSignal fires", async () => {
    let cancelled = false;
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(new Uint8Array(64));
      },
      cancel() {
        cancelled = true;
      },
    });
    const controller = new AbortController();
    const promise = readBoundedResponse(new Response(stream), MAX_RECORDING_BYTES, controller.signal);
    controller.abort();
    const err = await promise.catch((e) => e);
    expect(isAbortError(err)).toBe(true);
    expect(cancelled).toBe(true);
  });
});

describe("SessionLoadGuard", () => {
  it("prevents a stale download from replacing a newer file and preserves the previous review on failure", async () => {
    const guard = new SessionLoadGuard();
    let activeReview = "initial";
    expect(activeReview).toBe("initial");

    // Start slow download #1
    const first = guard.begin();
    let resolveSlow!: () => void;
    const slowDownload = new Promise<void>((resolve) => {
      resolveSlow = resolve;
    }).then(() => {
      if (!guard.isCurrent(first.token)) return;
      activeReview = "stale-download";
    });

    // User opens a newer local file before download #1 finishes.
    const second = guard.begin();
    expect(first.signal.aborted).toBe(true);
    expect(guard.isCurrent(first.token)).toBe(false);
    expect(guard.isCurrent(second.token)).toBe(true);
    activeReview = "newer-local-file";
    guard.finish(second.token);

    // Slow download finally completes, but cannot replace newer-local-file.
    resolveSlow();
    await slowDownload;
    expect(activeReview).toBe("newer-local-file");

    // A failing third load preserves activeReview untouched.
    const third = guard.begin();
    try {
      throw Error("Invalid recording");
    } catch {
      guard.finish(third.token);
    }
    expect(activeReview).toBe("newer-local-file");
    expect(guard.active).toBe(false);
  });

  it("cancels an in-flight load cleanly", () => {
    const guard = new SessionLoadGuard();
    const load = guard.begin();
    expect(guard.active).toBe(true);
    guard.cancel();
    expect(load.signal.aborted).toBe(true);
    expect(guard.isCurrent(load.token)).toBe(false);
    expect(guard.active).toBe(false);
  });
});

describe("decodeBase64", () => {
  it("decodes base64-encoded SSR1 recordings including whitespace", () => {
    const raw = ssr1([ss01(0, 0, [{ id: 1 }])]);
    const b64 = Buffer.from(raw).toString("base64");
    const wrapped = b64.slice(0, 20) + "\n  " + b64.slice(20);
    const { frames } = openSession(decodeBase64(wrapped));
    expect(frames).toHaveLength(1);
    expect(frames[0].tracks[0].id).toBe(1);
  });

  it("rejects empty and malformed base64 payloads", () => {
    expect(() => decodeBase64("")).toThrow("Empty recording");
    expect(() => decodeBase64("   \n")).toThrow("Empty recording");
    expect(() => decodeBase64("!!!not-base64!!!")).toThrow();
  });
});

describe("LiveDecodeTracker", () => {
  it("counts skipped frames, reports decode error reasons, and recovers visibly on a valid packet", () => {
    const tracker = new LiveDecodeTracker();
    const first = tracker.recordError(Error("Invalid frame size"));
    expect(first).toContain("1 invalid frame");
    expect(first).toContain("Invalid frame size");

    const second = tracker.recordError(Error("Invalid SS01 state"));
    expect(second).toContain("2 invalid frames");
    expect(second).toContain("Invalid SS01 state");
    expect(tracker.skipped).toBe(2);
    expect(tracker.consecutiveErrors).toBe(2);

    // A valid live packet recovers visibly.
    expect(tracker.recordValid()).toBe(true);
    expect(tracker.consecutiveErrors).toBe(0);
    expect(tracker.skipped).toBe(2);
    expect(tracker.recordValid()).toBe(false);

    tracker.reset();
    expect(tracker.skipped).toBe(0);
  });
});
