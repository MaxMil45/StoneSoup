// Optional ground overlays (runways, coast, roads, boundaries) and the distance scale bar. Pure functions.
// parseOverlays must match `normalize_overlays` in codec/stonesoup_webgpu_codec/__init__.py.
import { enu, type Origin } from "./ground.ts";
import { clean } from "./text.ts";

export const KINDS = ["runway", "coast", "road", "boundary", "line"] as const;
export type Kind = (typeof KINDS)[number];
type Pair = [number, number];
export type Overlay = { kind: Kind; name?: string; points?: Pair[]; points_enu_m?: Pair[] };
export type Line = { kind: Kind; name?: string; xy: Pair[] };

export const MAX_OVERLAYS = 32;
export const MAX_POINTS = 4096;
const MAX_NAME = 80;
const MAX_ENU_M = 1e7;

// Colour (0 to 1), opacity and line width in CSS pixels. Runways are the heaviest, the coast has its own hue.
export const style: Record<Kind, { rgb: number[]; alpha: number; width: number }> = {
  runway: { rgb: [0.92, 0.96, 1], alpha: 0.95, width: 3 },
  coast: { rgb: [0.3, 0.8, 0.62], alpha: 0.75, width: 1.6 },
  road: { rgb: [0.75, 0.7, 0.6], alpha: 0.55, width: 1.4 },
  boundary: { rgb: [0.7, 0.6, 0.9], alpha: 0.5, width: 1 },
  line: { rgb: [0.6, 0.72, 0.82], alpha: 0.5, width: 1.2 },
};

const num = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);

// The points when `raw` has at least 2 valid [a, b] pairs with |a| <= limits[0] and |b| <= limits[1].
function pairs(raw: unknown, limits: Pair): Pair[] | undefined {
  if (!Array.isArray(raw) || raw.length < 2) return;
  const out: Pair[] = [];
  for (const p of raw) {
    if (!Array.isArray(p) || p.length !== 2 || !num(p[0]) || !num(p[1]) || Math.abs(p[0]) > limits[0] || Math.abs(p[1]) > limits[1])
      return;
    out.push([p[0], p[1]]);
  }
  return out;
}

// Accepts metadata.overlays. Entries are taken in order: the first 32 valid ones are kept and one that would
// take the total past 4,096 points is skipped. lat/lon `points` need a valid origin.
export function parseOverlays(raw: unknown, origin: Origin | undefined): Overlay[] {
  const out: Overlay[] = [];
  let used = 0;
  for (const item of Array.isArray(raw) ? raw : []) {
    if (out.length >= MAX_OVERLAYS) break;
    if (!item || typeof item !== "object" || Array.isArray(item) || !KINDS.includes(item.kind)) continue;
    const { kind, name, points, points_enu_m: enuPoints } = item as Record<string, unknown>;
    const geodetic = points !== undefined && points !== null, local = enuPoints !== undefined && enuPoints !== null;
    if (geodetic === local || (geodetic && !origin)) continue;
    const list = pairs(geodetic ? points : enuPoints, geodetic ? [90, 180] : [MAX_ENU_M, MAX_ENU_M]);
    if (!list || used + list.length > MAX_POINTS) continue;
    const entry: Overlay = { kind: kind as Kind };
    const label = typeof name === "string" ? clean(name, Infinity) : "";
    if (label && Array.from(label).length <= MAX_NAME) entry.name = label;
    entry[geodetic ? "points" : "points_enu_m"] = list;
    out.push(entry);
    used += list.length;
  }
  return out;
}

// Scene metres (east, north) of every overlay point. lat/lon points use the same projection as the graticule.
export function overlayLines(overlays: readonly Overlay[], origin: Origin | undefined): Line[] {
  return overlays.map(({ kind, name, points, points_enu_m }) => ({
    kind, name, xy: points_enu_m ?? points!.map(([lat, lon]) => enu(origin!, lat, lon)),
  }));
}

// The longest 1, 2 or 5 times a power of ten metres that fits in `maxPx` pixels, with its length in pixels
// and a label ("500 m", "2 km"). Undefined when the scale is not a positive finite number.
export function scaleBar(pxPerMetre: number, maxPx = 120) {
  if (!(pxPerMetre > 0) || !Number.isFinite(pxPerMetre)) return;
  const fit = maxPx / pxPerMetre, unit = 10 ** Math.floor(Math.log10(fit));
  const metres = +([5, 2, 1].find((k) => k * unit <= fit)! * unit).toPrecision(1);
  return { metres, px: metres * pxPerMetre, label: metres >= 1000 ? `${metres / 1000} km` : `${metres} m` };
}
