import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { openSession, saveSession } from "./frame.ts";
import {
  formatFixAlerts,
  formatFixNis,
  fixRangeNote,
  formatFixSize,
  isNoiseFactor,
  parseFix,
} from "./fixResult.ts";

describe("parseFix and formatting", () => {
  it("parses valid results and formats bearing, shift, and noise factors", () => {
    const parsed = parseFix(
      {
        session_id: "abc",
        cause: "bearing",
        verdict: "this fix explains it",
        reason: "Removed the alert.",
        run: "Harbour radar",
        sensor: "one",
        scans: [7, 41],
        change: { kind: "bearing", unit: "deg", size: [-10.12], low: [-10.81], high: [-9.45], start: 14, problem: "" },
        before: { alerts: 0.631, nis: 6.54, verdict: "overconfident" },
        after: { alerts: 0.042, nis: 1.05, verdict: "consistent" },
      },
      "abc",
    );
    expect(parsed?.tone).toBe("explains");
    expect(formatFixSize(parsed!.change)).toBe("-10.1 deg (95% -10.8 to -9.45) from scan 14");
    expect(formatFixAlerts(parsed!.before)).toBe("63.1%");
    expect(formatFixAlerts(parsed!.after)).toBe("4.2%");
    expect(formatFixNis(parsed!.before)).toBe("6.54 overconfident");

    const shift = parseFix({
      verdict: "it only hides it",
      change: { kind: "shift", unit: "m", size: [60, -50], low: [50, -60], high: [70, -40], start: 10 },
    });
    expect(shift?.tone).toBe("hides");
    expect(formatFixSize(shift!.change)).toBe(
      "east +60 m (95% +50 to +70), north -50 m (95% -60 to -40) from scan 10",
    );

    const noise = parseFix({
      verdict: "can't tell",
      change: { kind: "measurement", unit: "x", size: [8.59], low: [6.73], high: [11], start: 0 },
    });
    expect(noise?.tone).toBe("unsure");
    expect(isNoiseFactor(noise!.change!.kind)).toBe(true);
    expect(formatFixSize(noise!.change)).toBe("x8.59 (rough range 6.73 to 11)");
  });

  it("says what the range of a noise factor rests on", () => {
    const change = (more: object) =>
      parseFix({ verdict: "can't tell", change: { kind: "process", unit: "x", size: [66.6], low: [41.4], high: [114], ...more } })!.change;
    const held = change({ level: 0.88, note: "About 88 times in 100." });
    expect(formatFixSize(held)).toBe("x66.6 (about 88% 41.4 to 114)");
    expect(fixRangeNote(held)).toBe("About 88 times in 100.");
    const rough = change({ level: null, note: "" });
    expect(formatFixSize(rough)).toBe("x66.6 (rough range 41.4 to 114)");
    expect(fixRangeNote(rough)).toContain("too narrow");
    const none = change({ level: null, low: [null], high: [null], note: "No range: it takes too long." });
    expect(formatFixSize(none)).toBe("x66.6 (range unavailable)");
    expect(fixRangeNote(none)).toBe("No range: it takes too long.");
    expect(fixRangeNote(change({}))).toContain("older version");
    for (const level of [0, 1, -2, NaN, "0.9"]) expect(formatFixSize(change({ level }))).toContain("rough range");
    expect(fixRangeNote(change({ kind: "bearing", unit: "deg" }))).toBe("");
    expect(fixRangeNote(change({ problem: "the scans do not settle its size" }))).toBe("");
    expect(fixRangeNote(null)).toBe("");
  });

  it("ignores a fix from another session_id", () => {
    expect(parseFix({ session_id: "other", verdict: "this fix explains it" }, "current")).toBeUndefined();
    expect(parseFix({ verdict: "can't tell" }, "current")?.verdict).toBe("can't tell");
  });

  it("handles missing, NaN, infinite, and odd values without throwing", () => {
    for (const odd of [undefined, null, 0, "x", [], {}, { session_id: 123, verdict: "can't tell" }])
      expect(parseFix(odd)).toBeUndefined();

    const bad = parseFix({
      verdict: "unexpected",
      reason: "<b>ok</b>\u0000",
      scans: [10, 2],
      change: { kind: "clock", unit: "s", size: [NaN], low: [Infinity], high: [-Infinity], start: -3 },
      before: { alerts: 1.5, nis: -1, verdict: "odd" },
      after: null,
    });
    expect(bad?.verdict).toBe("unknown");
    expect(bad?.tone).toBe("unsure");
    expect(bad?.scans).toBeNull();
    expect(bad?.reason).toBe("<b>ok</b>");
    expect(formatFixSize(bad!.change)).toBe("unknown");
    expect(formatFixAlerts(bad!.before)).toBe("unknown");
    expect(formatFixAlerts(bad!.after, "not run")).toBe("not run");
    expect(formatFixNis(bad!.before)).toBe("unknown");
  });

  it("opens an old session without fix and preserves fix across saveSession", () => {
    const raw = readFileSync(new URL("../tests/fixtures/golden.ssr", import.meta.url));
    const buf = raw.buffer.slice(raw.byteOffset, raw.byteOffset + raw.byteLength);
    const oldSession = openSession(buf);
    expect(oldSession.frames.length).toBeGreaterThan(0);
    expect(oldSession.metadata.fix).toBeUndefined();

    const fix = { session_id: "s1", cause: "noise", verdict: "can't tell", reason: "Too close to call." };
    const saved = saveSession(oldSession.frames, { ...oldSession.metadata, session_id: "s1", fix }, "file");
    return saved.arrayBuffer().then((out) => {
      const reopened = openSession(out);
      expect(reopened.metadata.fix).toEqual(fix);
      expect(parseFix(reopened.metadata.fix, reopened.metadata.session_id)?.verdict).toBe("can't tell");
    });
  });
});
