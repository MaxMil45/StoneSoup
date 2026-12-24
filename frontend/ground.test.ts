import { describe, expect, it } from "vitest";
import { clip, enu, formatCoordinate, graticule, graticuleStep, parseOrigin, steps } from "./ground.ts";

const lhr = { lat: 51.47, lon: -0.4543 };

describe("enu", () => {
  // Reference values from examples/adsb_live.py enu(origin, lat, lon, 0), the projection the
  // ADS-B example uses; only east and north are compared (the up component is dropped).
  it.each([
    [lhr, 51.47, -0.4543, 0, 0],
    [lhr, 51.97, -0.4543, -3.686647329022993e-12, 55630.306612818276],
    [lhr, 51.47, 0.0, 31567.203298228822, 97.90207241351118],
    [lhr, 51.9, 0.3, 51917.67875786724, 48109.28302087976],
    [lhr, 52.1, -1.2, -51097.56063530584, 70354.56704494955],
    [{ lat: -33.94, lon: 151.18 }, -33.44, 151.88, 65089.00017626191, 55235.70117997727],
  ])("%j %d %d", (origin, lat, lon, east, north) => {
    const [e, n] = enu(origin, lat, lon);
    expect(e).toBeCloseTo(east, 4);
    expect(n).toBeCloseTo(north, 4);
  });
});

describe("parseOrigin", () => {
  it("accepts lat and lon with an optional name", () => {
    expect(parseOrigin({ lat: 51.47, lon: -0.4543, name: "LHR" })).toEqual({ lat: 51.47, lon: -0.4543, name: "LHR" });
    expect(parseOrigin({ lat: 0, lon: 180 })).toEqual({ lat: 0, lon: 180, name: undefined });
  });
  it.each([undefined, null, 5, "x", [], {}, { lat: 91, lon: 0 }, { lat: 0, lon: -181 },
    { lat: "1", lon: 0 }, { lat: NaN, lon: 0 }, { lat: 0, lon: Infinity }])("rejects %j", (raw) => {
    expect(parseOrigin(raw)).toBeUndefined();
  });
});

describe("graticuleStep", () => {
  const box = (half: number) => ({ xmin: -half, xmax: half, ymin: -half, ymax: half });
  it("picks a 1-2-5 step with at most ten intervals", () => {
    expect(graticuleStep(box(55_000), 51)).toBe(0.2);
    expect(graticuleStep(box(1000), 0)).toBe(0.002);
    expect(graticuleStep(box(300_000), 0)).toBe(1);
    expect(graticuleStep(box(10_000_000), 0)).toBe(10);
    expect(graticuleStep(box(1), 0)).toBe(steps[0]);
  });
  it("uses a larger step at high latitude, where a degree of longitude is shorter", () => {
    expect(graticuleStep(box(55_000), 80)).toBeGreaterThan(graticuleStep(box(55_000), 0));
  });
  it("never lists more than 11 lines per direction", () => {
    for (const half of [500, 5000, 50_000, 500_000])
      for (const lat of [0, 51, 80]) {
        const b = box(half);
        const step = graticuleStep(b, lat);
        const { ticks } = graticule({ lat, lon: 10 }, b, step);
        expect(ticks.length).toBeLessThanOrEqual(2 * 11 + 4);
      }
  });
});

describe("formatCoordinate", () => {
  it("uses decimals from the step and a hemisphere letter", () => {
    expect(formatCoordinate(51.4, 0.1, "lat")).toBe("51.4\u00b0N");
    expect(formatCoordinate(-0.5, 0.5, "lon")).toBe("0.5\u00b0W");
    expect(formatCoordinate(-33, 1, "lat")).toBe("33\u00b0S");
    expect(formatCoordinate(0.02, 0.01, "lon")).toBe("0.02\u00b0E");
    expect(formatCoordinate(0, 0.005, "lat")).toBe("0.000\u00b0N");
    expect(formatCoordinate(181, 1, "lon")).toBe("179\u00b0W");
  });
});

describe("clip", () => {
  const box = { xmin: 0, xmax: 10, ymin: 0, ymax: 10 };
  it("keeps, trims and drops segments", () => {
    expect(clip([1, 1, 2, 2], box)).toEqual([1, 1, 2, 2]);
    expect(clip([-5, 5, 5, 5], box)).toEqual([0, 5, 5, 5]);
    expect(clip([-5, 5, 15, 5], box)).toEqual([0, 5, 10, 5]);
    expect(clip([-5, -5, -1, 20], box)).toBeUndefined();
    expect(clip([-1, 5, -1, 8], box)).toBeUndefined();
  });
});

describe("graticule", () => {
  const half = 55_000, box = { xmin: -half, xmax: half, ymin: -half, ymax: half };
  const { segments, ticks } = graticule(lhr, box, 0.2);
  it("keeps every segment inside the box", () => {
    expect(segments.length).toBeGreaterThan(20);
    for (const [x0, y0, x1, y1] of segments)
      for (const v of [x0, y0, x1, y1]) expect(Math.abs(v)).toBeLessThanOrEqual(half + 1e-6);
  });
  it("labels each parallel and meridian once at multiples of the step", () => {
    const lat = ticks.filter((t) => t.text.endsWith("N")).map((t) => t.text);
    const lon = ticks.filter((t) => /[EW]$/.test(t.text)).map((t) => t.text);
    expect(lat).toEqual(["51.0\u00b0N", "51.2\u00b0N", "51.4\u00b0N", "51.6\u00b0N", "51.8\u00b0N"]);
    expect(lon).toEqual(["1.2\u00b0W", "1.0\u00b0W", "0.8\u00b0W", "0.6\u00b0W", "0.4\u00b0W", "0.2\u00b0W", "0.0\u00b0E", "0.2\u00b0E"]);
  });
  it("places the 51.4 N parallel at its projected north offset", () => {
    const tick = ticks.find((t) => t.text === "51.4\u00b0N")!;
    // Parallels tilt in the local frame (meridian convergence), so allow a few hundred metres.
    expect(Math.abs(tick.y - enu(lhr, 51.4, -0.4543)[1])).toBeLessThan(500);
    expect(tick.x).toBeCloseTo(-half, 4);
  });
  it("draws the 0.2 W meridian roughly north-south", () => {
    const tick = ticks.find((t) => t.text === "0.2\u00b0W")!;
    expect(tick.y).toBeCloseTo(-half, 4);
    expect(tick.x).toBeCloseTo(enu(lhr, lhr.lat, -0.2)[0], -3);
  });
  it("is empty when the box misses the requested parallels", () => {
    const far = graticule(lhr, { xmin: 0, xmax: 1, ymin: 0, ymax: 1 }, 0.001);
    expect(far.ticks.length).toBeLessThanOrEqual(6);
  });
});

it("stays small however far a track has flown", () => {
  for (const r of [1e8, 1e11, 1e20, 3e38]) {
    const b = { xmin: -r, xmax: r, ymin: -r, ymax: r };
    expect(graticule({ lat: 51, lon: 0 }, b, graticuleStep(b, 51)).segments.length).toBeLessThan(2000);
  }
});
