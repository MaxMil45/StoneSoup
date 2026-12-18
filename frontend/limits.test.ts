import { describe, expect, it } from "vitest";
import { decode, openSession, saveSession } from "./frame.ts";
import { HistoryBuffer, type Frame } from "./history.ts";
import { buffer, paired, ss01 } from "./testing.ts";

// The biggest stream the viewer accepts: 1,024 tracks, so 16 + 128 × 1,024 = 131,088 bytes a frame.
const TRACKS = 1024;
const rows = Array.from({ length: TRACKS }, (_, i) => ({ id: i + 1, mean: [i * 10, 1, i * 20, 2, 300, 0] }));
const base = ss01(0, 0, rows);
const MiB = 1024 * 1024;

// Copy the one frame and patch its sequence number, so 255 frames cost milliseconds, not a second each.
const ssr1 = (frames: number) => {
  const out = new Uint8Array(4 + frames * (4 + base.length));
  out.set(new TextEncoder().encode("SSR1"));
  const view = new DataView(out.buffer);
  for (let i = 0; i < frames; i++) {
    const at = 4 + i * (4 + base.length);
    view.setUint32(at, base.length, true);
    out.set(base, at + 4);
    view.setUint32(at + 8, i, true);
  }
  return buffer(out);
};

describe("1,024-track recordings against the 32 MiB cap", () => {
  it("has the arithmetic the docs quote", () => {
    expect(base.length).toBe(131_088);
    expect(Math.floor((32 * MiB - 4) / (base.length + 4))).toBe(255);
    expect(ssr1(255).byteLength).toBe(33_428_464);
    expect(ssr1(256).byteLength).toBe(33_559_556);
  });

  it("opens 255 frames, the most that fit, and saves them again", async () => {
    const { frames } = openSession(ssr1(255));
    expect(frames).toHaveLength(255);
    expect(frames[254].seq).toBe(254);
    const blob = saveSession(frames, { scenario: "big" }, "file");
    expect(blob.size).toBeLessThanOrEqual(32 * MiB);
    // The file we write is one the viewer opens again.
    expect(openSession(await blob.arrayBuffer()).frames).toHaveLength(255);
  });

  it("rejects 256 frames whole rather than keeping a prefix", () => {
    expect(() => openSession(ssr1(256))).toThrow("Invalid recording size");
    expect(() => openSession(ssr1(1600))).toThrow("Invalid recording size");
  });

  it("refuses to save 256 frames, with advice", () => {
    const frame = decode(buffer(base));
    expect(() => saveSession(Array(256).fill(frame), {}, "live")).toThrow("Session exceeds 32 MiB");
    expect(saveSession(Array(255).fill(frame), {}, "live").size).toBeLessThanOrEqual(32 * MiB);
  });
});

describe("the 128 MiB review budget at 1,024 tracks", () => {
  const frame = decode(buffer(base));
  const kept = (f: Frame) => {
    const h = new HistoryBuffer();
    for (let i = 0; i < 1600; i++) h.push({ ...f, seq: i });
    return h.live;
  };

  it("keeps 113 single frames out of 1,600, the newest ones", () => {
    const live = kept(frame);
    expect(live).toHaveLength(113);
    expect(live[0].seq).toBe(1600 - 113);
    expect(live[112].seq).toBe(1599);
  });

  it("keeps fewer paired frames", () => {
    const rows2 = rows.map((r) => ({ ...r }));
    const pair = decode(buffer(paired(0, 0, rows2, rows.map(() => [0, 0, 0, 0, 0, 0]))));
    expect(kept(pair).length).toBe(56);
  });

  it("holds well under the 32 MiB cap, so a saved live window always opens", async () => {
    const live = kept(frame);
    const blob = saveSession(live, {}, "live");
    expect(blob.size).toBeLessThan(32 * MiB);
    expect(openSession(await blob.arrayBuffer()).frames).toHaveLength(113);
  });
});
