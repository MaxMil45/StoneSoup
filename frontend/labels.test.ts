import { describe, expect, it, vi } from "vitest";
import { createDomLabelMetrics, createLabelPlacer, firstInView, type PlacedLabel } from "./labels.ts";

function overlaps(a: PlacedLabel, b: PlacedLabel) {
  return !(
    a.left + a.width <= b.left ||
    b.left + b.width <= a.left ||
    a.top + a.height <= b.top ||
    b.top + b.height <= a.top
  );
}

function assertClean(placed: PlacedLabel[], w: number, h: number) {
  for (const p of placed) {
    expect(p.left).toBeGreaterThanOrEqual(4);
    expect(p.top).toBeGreaterThanOrEqual(4);
    expect(p.left + p.width).toBeLessThanOrEqual(w - 4);
    expect(p.top + p.height).toBeLessThanOrEqual(h - 4);
  }
  for (let i = 0; i < placed.length; i++) {
    for (let j = i + 1; j < placed.length; j++) {
      expect(overlaps(placed[i], placed[j])).toBe(false);
    }
  }
}

describe("label placement", () => {
  it("handles empty and single-label scenes", () => {
    const placer = createLabelPlacer();
    expect(placer.place([], 800, 600)).toEqual([]);
    const one = placer.place(
      [{ key: "t:1", text: "T-01 · 100 m", x: 400, y: 300, cls: "selected", priority: 4 }],
      800,
      600,
    );
    expect(one).toHaveLength(1);
    assertClean(one, 800, 600);
  });

  it("separates coincident primary labels without overlapping or clipping", () => {
    const placer = createLabelPlacer();
    const placed = placer.place(
      [
        { key: "focus", text: "Tracker's estimate", x: 640, y: 400, ox: 9, oy: -45, cls: "selected", priority: 4 },
        { key: "truth", text: "True position", x: 640, y: 400, ox: 17, oy: -19, cls: "selected", priority: 3 },
        { key: "err", text: "25 m off", x: 640, y: 400, ox: 10, oy: -18, cls: "real", priority: 2 },
      ],
      1280,
      800,
    );
    expect(placed).toHaveLength(3);
    assertClean(placed, 1280, 800);
  });

  it("drops crowded secondary labels instead of overlapping", () => {
    const placer = createLabelPlacer();
    const specs = Array.from({ length: 30 }, (_, i) => ({
      key: `t:${i}`,
      text: `TRACK-${i}`,
      x: 400,
      y: 300,
      cls: "track" as const,
    }));
    const placed = placer.place(specs, 800, 600);
    expect(placed.length).toBeGreaterThan(0);
    expect(placed.length).toBeLessThan(specs.length);
    assertClean(placed, 800, 600);
  });

  it("clamps labels at every edge and caps long names to viewport width", () => {
    const placer = createLabelPlacer();
    const corners: [number, number][] = [
      [0, 0],
      [390, 0],
      [0, 844],
      [390, 844],
    ];
    for (const [x, y] of corners) {
      const placed = placer.place(
        [{ key: "long", text: "A".repeat(80), x, y, cls: "selected" }],
        390,
        844,
      );
      expect(placed).toHaveLength(1);
      assertClean(placed, 390, 844);
    }
  });

  it("leaves out labels for things that are out of view", () => {
    const placer = createLabelPlacer();
    const at = (x: number, y: number) =>
      placer.place([{ key: "truth", text: "True position", x, y, cls: "selected", priority: 3 }], 800, 600);
    for (const [x, y] of [[-200, 300], [1000, 300], [400, -200], [400, 800]]) expect(at(x, y)).toEqual([]);
    expect(at(799, 300)).toHaveLength(1);
  });

  it("keeps the previous close slot across frames to avoid jumping", () => {
    const placer = createLabelPlacer();
    const first = placer.place(
      [
        { key: "focus", text: "Tracker's estimate", x: 500, y: 300, ox: 9, oy: -34, cls: "selected", priority: 4 },
        { key: "truth", text: "True position", x: 470, y: 290, ox: 17, oy: -19, cls: "selected", priority: 3 },
      ],
      1000,
      600,
    );
    const t1 = first.find((p) => p.key === "truth")!;
    // Move slightly while the preferred slot would still conflict, then open up space.
    const second = placer.place(
      [
        { key: "focus", text: "Tracker's estimate", x: 500, y: 300, ox: 9, oy: -34, cls: "selected", priority: 4 },
        { key: "truth", text: "True position", x: 470, y: 260, ox: 17, oy: -19, cls: "selected", priority: 3 },
      ],
      1000,
      600,
    );
    const t2 = second.find((p) => p.key === "truth")!;
    expect(t2.left - 470).toBe(t1.left - 470);
    assertClean(second, 1000, 600);
  });
});

describe("firstInView", () => {
  const flat = ([x, y]: number[]) => [x, y, 1];
  it("keeps the first point when it is in the picture", () => {
    expect(firstInView([[10, 20], [900, 20]], flat, 800, 600)).toEqual([10, 20]);
  });
  it("finds where a line enters, even with both ends outside", () => {
    expect(firstInView([[-100, 300], [900, 300]], flat, 800, 600)).toEqual([0, 300]);
    expect(firstInView([[-300, -300], [-100, 300], [900, 300]], flat, 800, 600)).toEqual([0, 300]);
    expect(firstInView([[400, 700], [400, 500]], flat, 800, 600)).toEqual([400, 600]);
  });
  it("gives nothing when the line stays outside or only passes a corner", () => {
    expect(firstInView([[-100, 0], [-100, 600]], flat, 800, 600)).toBeUndefined();
    expect(firstInView([[-100, 50], [50, -100]], flat, 800, 600)).toBeUndefined();
    expect(firstInView([[-5, -5]], flat, 800, 600)).toBeUndefined();
  });
  it("cuts the part of a line behind the camera", () => {
    // Camera at 0 looking along +y, picture 200 wide: screen x = 100 + 100 * x / y.
    const view = ([x, y]: number[]) => [100 * y + 100 * x, 50 * y, y];
    const [x, y] = firstInView([[2, -10], [2, 10]], view, 200, 100)!;
    expect(x).toBe(2);
    expect(y).toBeCloseTo(2);
    expect(firstInView([[2, -10], [2, -1]], view, 200, 100)).toBeUndefined();
  });
});

describe("DOM label metrics caching", () => {
  it("reuses probed styles and measured widths until size or DPR changes", () => {
    const measureText = vi.fn((text: string) => ({
      width: text.length * 7,
      fontBoundingBoxAscent: 9,
      fontBoundingBoxDescent: 3,
    }));
    const ctx = { font: "", measureText };
    const createElement = vi.fn((tag: string) => {
      if (tag === "canvas") return { getContext: () => ctx };
      return {
        className: "",
        style: { cssText: "" },
        setAttribute: vi.fn(),
        remove: vi.fn(),
      };
    });
    const getComputedStyle = vi.fn(() => ({
      fontWeight: "400",
      fontSize: "12px",
      fontFamily: "monospace",
      lineHeight: "15",
      getPropertyValue: () => "0px",
    }));
    const tagsEl = {
      clientWidth: 800,
      clientHeight: 600,
      appendChild: vi.fn(),
    } as unknown as HTMLElement;

    vi.stubGlobal("document", { createElement });
    vi.stubGlobal("getComputedStyle", getComputedStyle);
    vi.stubGlobal("devicePixelRatio", 1);
    try {
      const m1 = createDomLabelMetrics(tagsEl);
      const m2 = createDomLabelMetrics(tagsEl);
      expect(m2).toBe(m1);
      expect(createElement).toHaveBeenCalledTimes(2); // 1 canvas + 1 probe
      expect(getComputedStyle).toHaveBeenCalledTimes(4);

      const callsAfterProbe = measureText.mock.calls.length;
      expect(m1.width("T-01", "track")).toBe(m1.width("T-01", "track"));
      expect(measureText.mock.calls.length).toBe(callsAfterProbe + 1);

      // Resize invalidates the cached probe.
      (tagsEl as unknown as { clientWidth: number }).clientWidth = 900;
      const m3 = createDomLabelMetrics(tagsEl);
      expect(m3).not.toBe(m1);
      expect(createElement).toHaveBeenCalledTimes(4);

      // DPR change invalidates the cached probe.
      vi.stubGlobal("devicePixelRatio", 2);
      const m4 = createDomLabelMetrics(tagsEl);
      expect(m4).not.toBe(m3);
      expect(createElement).toHaveBeenCalledTimes(6);
    } finally {
      vi.unstubAllGlobals();
    }
  });
});
