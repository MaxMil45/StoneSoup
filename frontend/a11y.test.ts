import { describe, expect, it } from "vitest";
import { KEYBOARD_SHORTCUTS, summarizePlot } from "./a11y.ts";

describe("summarizePlot", () => {
  it("explains ANIS alerts and nominal bounds in plain text", () => {
    const alert = summarizePlot({
      mode: "ANIS",
      values: [2.1, 6.59],
      limits: [4.38, 4.38],
      spanSeconds: 5,
    });
    expect(alert).toContain("6.59");
    expect(alert).toContain("4.38");
    expect(alert).toContain("above bound — alert");
    expect(alert).toContain("peak 6.59");

    const ok = summarizePlot({
      mode: "ANIS",
      values: [3.2, 2.4],
      limits: [4.38, 4.38],
      spanSeconds: 5,
    });
    expect(ok).toContain("within bound");
    expect(ok).toContain("peak 3.20");
  });

  it("summarizes NEES band status, 3D error, GOSPA, empty series and lost frames", () => {
    const band = [1.237, 14.449];
    expect(summarizePlot({ mode: "NEES", values: [5.5], band, spanSeconds: 1 })).toContain("inside 95% band");
    expect(summarizePlot({ mode: "NEES", values: [18.2], band, spanSeconds: 1 })).toContain("above 95% band");
    expect(summarizePlot({ mode: "NEES", values: [0.5], band, spanSeconds: 1 })).toContain("below 95% band");
    expect(summarizePlot({ mode: "Error", values: [12.3, 355.47], spanSeconds: 5 })).toContain("355.5 m");
    expect(summarizePlot({ mode: "GOSPA", values: [104.5], spanSeconds: 2, lostFrames: 3 })).toContain("3 lost frames");
    expect(summarizePlot({ mode: "ANIS", values: [NaN], spanSeconds: 0 })).toContain("no finite samples");
  });

  it("judges NEES against the band of the track on show, not a fixed one", () => {
    // Four dimensions: 12 is above the band there and inside the band of six dimensions.
    const four = summarizePlot({ mode: "NEES", values: [12], band: [0.484, 11.143], spanSeconds: 1 });
    expect(four).toContain("above 95% band 0.48–11.14");
    expect(summarizePlot({ mode: "NEES", values: [12], band: [NaN, NaN], spanSeconds: 1 })).not.toContain("band");
  });

  it("lists camera and playback shortcuts", () => {
    expect(KEYBOARD_SHORTCUTS.some(([k]) => k.includes("A / D"))).toBe(true);
    expect(KEYBOARD_SHORTCUTS.some(([k]) => k === "?")).toBe(true);
  });
});
