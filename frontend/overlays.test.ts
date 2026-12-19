import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { enu, parseOrigin } from "./ground.ts";
import { MAX_OVERLAYS, MAX_POINTS, overlayLines, parseOverlays, scaleBar, style } from "./overlays.ts";

const cases: { name: string; origin: unknown; input: unknown; expected: unknown }[] = JSON.parse(
  readFileSync(new URL("../tests/fixtures/overlay_cases.json", import.meta.url), "utf8"),
);
const line = (n = 2, kind = "line") => ({ kind, points_enu_m: Array.from({ length: n }, (_, i) => [i, 0]) });

describe("parseOverlays", () => {
  // tests/test_overlays.py runs the same cases through normalize_overlays, so the two validators agree.
  for (const c of cases) it(c.name, () => expect(parseOverlays(c.input, parseOrigin(c.origin))).toEqual(c.expected));

  it("keeps at most 32 entries", () => {
    expect(parseOverlays(Array(40).fill(line()), undefined)).toHaveLength(MAX_OVERLAYS);
    expect(parseOverlays([...Array(40).fill({ kind: "x" }), ...Array(40).fill(line())], undefined)).toHaveLength(MAX_OVERLAYS);
  });
  it("caps the total at 4,096 points and skips an entry that does not fit", () => {
    const out = parseOverlays([line(4000), line(100), line(96), line(2)], undefined);
    expect(out.map((o) => o.points_enu_m!.length)).toEqual([4000, 96]);
    expect(parseOverlays([line(MAX_POINTS + 1)], undefined)).toEqual([]);
    expect(parseOverlays([line(MAX_POINTS)], undefined)).toHaveLength(1);
  });
  it("never throws and rejects non-finite numbers", () => {
    const origin = parseOrigin({ lat: 0, lon: 0 });
    for (const odd of [undefined, null, 1, "x", [null, [], NaN], [{ kind: "line", points: [[0, 0], [NaN, 0]] }],
      [{ kind: "line", points_enu_m: [[0, 0], [Infinity, 0]] }]])
      expect(parseOverlays(odd, origin)).toEqual([]);
  });
});

describe("overlayLines", () => {
  const origin = parseOrigin({ lat: 51.47, lon: -0.4543 })!;
  it("projects lat/lon points with the graticule's projection and passes ENU points through", () => {
    const [a, b] = overlayLines(
      parseOverlays([{ kind: "runway", points: [[51.47, -0.4543], [51.48, -0.4543]] },
        { kind: "road", points_enu_m: [[1, 2], [3, 4]] }], origin), origin);
    expect(a.xy[0][0]).toBeCloseTo(0, 6);
    expect(a.xy[0][1]).toBeCloseTo(0, 6);
    expect(a.xy[1]).toEqual(enu(origin, 51.48, -0.4543));
    // 0.01 degrees of latitude is about 1,112 m north at 51.5 degrees.
    expect(a.xy[1][0]).toBeCloseTo(0, 3);
    expect(a.xy[1][1]).toBeGreaterThan(1110);
    expect(a.xy[1][1]).toBeLessThan(1114);
    expect(b.xy).toEqual([[1, 2], [3, 4]]);
  });
  it("gives a lat/lon point 0.01 degrees east a matching east distance", () => {
    const [{ xy }] = overlayLines(parseOverlays([{ kind: "line", points: [[51.47, -0.4543], [51.47, -0.4443]] }], origin), origin);
    expect(xy[1][0]).toBeGreaterThan(690);
    expect(xy[1][0]).toBeLessThan(700);
  });
  it("styles runways heavier and brighter than other kinds", () => {
    for (const kind of ["coast", "road", "boundary", "line"] as const) {
      expect(style.runway.width).toBeGreaterThan(style[kind].width);
      expect(style.runway.alpha).toBeGreaterThan(style[kind].alpha);
    }
    expect(style.coast.rgb).not.toEqual(style.line.rgb);
  });
});

describe("scaleBar", () => {
  it("picks the longest 1, 2 or 5 times a power of ten that fits in 120 px", () => {
    // 0.1 px per metre: 1,200 m fits in 120 px, so the bar is 1 km long, 100 px.
    expect(scaleBar(0.1)).toEqual({ metres: 1000, px: 100, label: "1 km" });
    // Zooming in by 2 gives 0.2 px per metre: 600 m fits, so 500 m.
    const near = scaleBar(0.2)!;
    expect(near).toMatchObject({ metres: 500, label: "500 m" });
    expect(near.px).toBeCloseTo(100, 9);
    expect(scaleBar(0.0333)).toMatchObject({ metres: 2000, label: "2 km" });
    expect(scaleBar(300)).toMatchObject({ metres: 0.2, label: "0.2 m" });
    expect(scaleBar(1)).toMatchObject({ metres: 100, label: "100 m" });
  });
  it("never exceeds the limit and is within a factor of 2.5 of it", () => {
    for (let p = 1e-4; p < 1e4; p *= 1.37) {
      const bar = scaleBar(p, 120)!;
      expect(bar.px).toBeLessThanOrEqual(120 + 1e-9);
      expect(bar.px).toBeGreaterThan(120 / 2.5 - 1e-9);
    }
  });
  it("returns nothing for a scale that is not positive and finite", () => {
    for (const bad of [0, -1, NaN, Infinity]) expect(scaleBar(bad)).toBeUndefined();
  });
});
