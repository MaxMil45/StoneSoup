import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { claim, claimBars, surpriseBar } from "./bars.ts";
import { openSession } from "./frame.ts";

const bytes = readFileSync(new URL("../examples/manoeuvre.ssr", import.meta.url));
const { frames } = openSession(bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.length));

// The introduction shows T-01 at 35 s. If the sample changes, its words must be read again.
describe("the introduction's moment in manoeuvre.ssr", () => {
  const frame = frames.find((f) => f.time >= 35)!;
  const at = frame.pair![0].tracks.findIndex((t) => t.id === 1), a = frame.pair![0].tracks[at];
  const other = frame.pair![1].tracks.findIndex((t) => t.id === 1), b = frame.pair![1].tracks[other];
  it("has tracker A alerting, with an error far outside what it claims", () => {
    const { claimed, error } = claim(a, frame.pair![0].truth![at]!);
    expect(a.flags & 1).toBe(1);
    expect(error).toBeGreaterThan(6 * claimed);
  });
  it("has tracker B nominal, with its error inside what it claims", () => {
    const { claimed, error } = claim(b, frame.pair![1].truth![other]!);
    expect(b.flags).toBe(0);
    expect(error).toBeLessThan(claimed);
  });
  it("draws both lengths on one scale and marks the alert limit", () => {
    expect(claimBars(a, frame.pair![0].truth![at]!)).toMatch(/width:15\.\d%.*38\.1 m.*width:100\.0%/);
    expect(surpriseBar(a)).toMatch(/class="bar bad".*10\.2 \/ limit 4\.4.*<u /);
    expect(surpriseBar({ ...a, flags: 2 })).toBe("");
    expect(surpriseBar({ ...a, avg: NaN })).toBe("");
  });
});
