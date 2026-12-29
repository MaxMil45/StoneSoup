import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { MAX_DRAWN, detectionMarks, detectionSummary } from "./detectionOverlay.ts";
import { openSession } from "./frame.ts";
import { buffer } from "./testing.ts";

const { frames } = openSession(buffer(readFileSync(new URL("../examples/crossing.ssr", import.meta.url))));
const frame = frames[24];

describe("detectionMarks", () => {
  it("places every detection of the seeded crossing and links them to each tracker's own tracks", () => {
    const a = detectionMarks(frame, 0), b = detectionMarks(frame, 1);
    expect(a).toHaveLength(4);
    expect(b.map((m) => [m.east, m.north])).toEqual(a.map((m) => [m.east, m.north]));
    const ids = (marks: typeof a) => marks.map((m) => m.link?.id ?? null);
    expect(ids(a)).not.toEqual(ids(b));
    expect(ids(a).filter((v) => v !== null).length).toBeGreaterThan(ids(b).filter((v) => v !== null).length);
    for (const m of a) if (m.link) expect(frame.tracks.some((t) => t.id === m.link!.id)).toBe(true);
  });
  it("draws nothing without the block", () => {
    expect(detectionMarks(undefined, 0)).toEqual([]);
    expect(detectionMarks({ ...frame, detections: undefined }, 0)).toEqual([]);
    expect(detectionSummary({ ...frame, detections: undefined }, 0)).toBe("");
  });
  it("leaves out detections without a position and puts a missing height on the ground", () => {
    const points = new Float32Array([1, 2, 3, NaN, 5, 6, 7, 8, NaN, 9, NaN, 1]);
    const links = new Uint32Array(4).fill(0xffffffff);
    const marks = detectionMarks({ ...frame, detections: { points, links: [links, links], truncated: false } }, 0);
    expect(marks.map((m) => [m.index, m.east, m.north, m.up, m.link])).toEqual([
      [0, 1, 2, 3, undefined],
      [2, 7, 8, 0, undefined],
    ]);
  });
  it("bounds how many are drawn and says when a scan was cut", () => {
    const n = MAX_DRAWN + 10;
    const links = new Uint32Array(n).fill(0xffffffff);
    const big = { ...frame, detections: { points: new Float32Array(3 * n), links: [links, links], truncated: true } };
    expect(detectionMarks(big, 0)).toHaveLength(MAX_DRAWN);
    expect(detectionSummary(big, 1)).toBe(`${n} detections, 0 used by tracker B (scan cut at 4,096)`);
  });
  it("uses singular for one detection and handles empty scans and shared points", () => {
    const one = {
      ...frame,
      pair: undefined,
      detections: { points: new Float32Array([1, 2, 0]), links: [new Uint32Array([frame.tracks[0].id])], truncated: false },
    };
    expect(detectionSummary(one, 0)).toBe("1 detection, 1 used by the tracker");
    const empty = {
      ...frame,
      pair: undefined,
      detections: { points: new Float32Array(0), links: [new Uint32Array(0)], truncated: false },
    };
    expect(detectionMarks(empty, 0)).toEqual([]);
    expect(detectionSummary(empty, 0)).toBe("0 detections, 0 used by the tracker");
    const shared = {
      ...frame,
      pair: undefined,
      detections: {
        points: new Float32Array([5, 6, 0, 5, 6, 0]),
        links: [new Uint32Array([frame.tracks[0].id, frame.tracks[1].id])],
        truncated: false,
      },
    };
    expect(detectionMarks(shared, 0).map((m) => m.link?.id)).toEqual([frame.tracks[0].id, frame.tracks[1].id]);
  });
});
