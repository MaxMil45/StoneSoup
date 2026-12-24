// Lat/lon graticule on the ground plane. Pure functions, no DOM, so they can be unit tested.
// The projection is the one examples/adsb_live.py uses to turn fixes into scene metres:
// WGS-84 geodetic to ECEF, then rotated into the east/north/up frame at the origin (height 0).

export type Origin = { lat: number; lon: number; name?: string };
export type Box = { xmin: number; xmax: number; ymin: number; ymax: number };
export type Segment = [number, number, number, number];
export type Tick = { x: number; y: number; text: string };

const E2 = 6.69437999014e-3;
const radians = (v: number) => (v * Math.PI) / 180;
// Metres per degree of latitude, rounded down a little so degree ranges are never too small.
const METRES_PER_DEGREE = 110_000;
// Candidate steps in degrees: 0.001, 0.002, 0.005, 0.01 ... 10.
export const steps = [...[-3, -2, -1, 0].flatMap((e) => [1, 2, 5].map((m) => +(m * 10 ** e).toPrecision(1))), 10];
// The graticule aims for at most this many intervals across the larger of the two degree spans.
const MAX_INTERVALS = 10;
const SEGMENTS_PER_LINE = 16;

function ecef(lat: number, lon: number, h: number) {
  const p = radians(lat), l = radians(lon);
  const n = 6378137 / Math.sqrt(1 - E2 * Math.sin(p) ** 2);
  return [(n + h) * Math.cos(p) * Math.cos(l), (n + h) * Math.cos(p) * Math.sin(l), (n * (1 - E2) + h) * Math.sin(p)];
}

// East and north metres of a point on the ellipsoid relative to the origin. The up component
// (about -d²/2R, 196 m at 50 km) is dropped so the graticule lies in the z = 0 ground plane.
export function enu(origin: Origin, lat: number, lon: number): [number, number] {
  const p = radians(origin.lat), l = radians(origin.lon);
  const a = ecef(lat, lon, 0), b = ecef(origin.lat, origin.lon, 0);
  const d = [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
  const east = [-Math.sin(l), Math.cos(l), 0];
  const up = [Math.cos(p) * Math.cos(l), Math.cos(p) * Math.sin(l), Math.sin(p)];
  const north = [up[1] * east[2] - up[2] * east[1], up[2] * east[0] - up[0] * east[2], up[0] * east[1] - up[1] * east[0]];
  const dot = (u: number[]) => u[0] * d[0] + u[1] * d[1] + u[2] * d[2];
  return [dot(east), dot(north)];
}

// Accepts metadata.origin: {lat, lon, name?} with lat in [-90, 90] and lon in [-180, 180].
export function parseOrigin(raw: unknown): Origin | undefined {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return;
  const { lat, lon, name } = raw as Record<string, unknown>;
  if (typeof lat !== "number" || typeof lon !== "number" || !Number.isFinite(lat) || !Number.isFinite(lon)
    || Math.abs(lat) > 90 || Math.abs(lon) > 180) return;
  return { lat, lon, name: typeof name === "string" ? name : undefined };
}

// Smallest step in degrees that leaves at most MAX_INTERVALS intervals across the box.
export function graticuleStep(box: Box, lat: number) {
  const north = Math.max(Math.abs(box.ymin), Math.abs(box.ymax)) / METRES_PER_DEGREE;
  const span = Math.max((box.ymax - box.ymin) / METRES_PER_DEGREE,
    (box.xmax - box.xmin) / (METRES_PER_DEGREE * Math.max(0.05, Math.cos(radians(Math.min(89.9, Math.abs(lat) + north))))));
  return steps.find((s) => span / s <= MAX_INTERVALS) ?? steps[steps.length - 1];
}

export function formatCoordinate(value: number, step: number, axis: "lat" | "lon") {
  const decimals = Math.max(0, Math.ceil(-Math.log10(step) - 1e-9));
  const v = axis === "lon" ? ((((value + 180) % 360) + 360) % 360) - 180 : value;
  const hemisphere = axis === "lat" ? (v >= 0 ? "N" : "S") : v >= 0 ? "E" : "W";
  return Math.abs(v).toFixed(decimals) + "\u00b0" + hemisphere;
}

// Liang-Barsky clip of one segment to the box. Returns undefined if nothing is inside.
export function clip(s: Segment, box: Box): Segment | undefined {
  const [x0, y0, x1, y1] = s, dx = x1 - x0, dy = y1 - y0;
  let t0 = 0, t1 = 1;
  for (const [p, q] of [[-dx, x0 - box.xmin], [dx, box.xmax - x0], [-dy, y0 - box.ymin], [dy, box.ymax - y0]]) {
    if (p === 0) {
      if (q < 0) return;
    } else {
      const r = q / p;
      if (p < 0) { if (r > t1) return; t0 = Math.max(t0, r); }
      else { if (r < t0) return; t1 = Math.min(t1, r); }
    }
  }
  return [x0 + t0 * dx, y0 + t0 * dy, x0 + t1 * dx, y0 + t1 * dy];
}

// Parallels and meridians at multiples of step degrees, clipped to box (scene metres).
// Each line is sampled in SEGMENTS_PER_LINE pieces because parallels curve in the local frame.
// Parallels are labelled at their west end and meridians at their south end.
export function graticule(origin: Origin, box: Box, step: number) {
  const segments: Segment[] = [], ticks: Tick[] = [];
  // Past the Earth's own size there is nothing to draw, however far a track has flown.
  if (!(Math.max(box.xmax - box.xmin, box.ymax - box.ymin) < 1e8)) return { segments, ticks };
  const north = Math.max(Math.abs(box.ymin), Math.abs(box.ymax)) / METRES_PER_DEGREE;
  const latMin = Math.max(-90, origin.lat + box.ymin / METRES_PER_DEGREE - step);
  const latMax = Math.min(90, origin.lat + box.ymax / METRES_PER_DEGREE + step);
  const scale = METRES_PER_DEGREE * Math.max(0.05, Math.cos(radians(Math.min(89.9, Math.abs(origin.lat) + north))));
  const lonMin = Math.max(origin.lon - 180, origin.lon + box.xmin / scale - step);
  const lonMax = Math.min(origin.lon + 180, origin.lon + box.xmax / scale + step);
  const round = (v: number) => +v.toFixed(9);
  function trace(points: [number, number][], text: string, pick: (a: [number, number], b: [number, number]) => boolean) {
    let best: [number, number] | undefined;
    for (let i = 1; i < points.length; i++) {
      const c = clip([...points[i - 1], ...points[i]] as Segment, box);
      if (!c) continue;
      segments.push(c);
      for (const q of [[c[0], c[1]], [c[2], c[3]]] as [number, number][])
        if (!best || pick(q, best)) best = q;
    }
    if (best) ticks.push({ x: best[0], y: best[1], text });
  }
  for (let k = Math.ceil(latMin / step); k * step <= latMax; k++) {
    const lat = round(k * step);
    const points = Array.from({ length: SEGMENTS_PER_LINE + 1 }, (_, i) =>
      enu(origin, lat, lonMin + ((lonMax - lonMin) * i) / SEGMENTS_PER_LINE));
    trace(points, formatCoordinate(lat, step, "lat"), (a, b) => a[0] < b[0]);
  }
  for (let k = Math.ceil(lonMin / step); k * step <= lonMax; k++) {
    const lon = round(k * step);
    const points = Array.from({ length: SEGMENTS_PER_LINE + 1 }, (_, i) =>
      enu(origin, latMin + ((latMax - latMin) * i) / SEGMENTS_PER_LINE, lon));
    trace(points, formatCoordinate(lon, step, "lon"), (a, b) => a[1] < b[1]);
  }
  return { segments, ticks };
}
