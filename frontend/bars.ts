import { eigen } from "./frame.ts";
import type { Frame } from "./history.ts";

type Track = Frame["tracks"][number];

type Bar = { label: string; value: string; size: number; tone: string; limit?: number };

function draw(rows: Bar[]) {
  return rows.map(({ label, value, size, tone, limit }) =>
    `<div class="bar ${tone}"><span>${label}</span><b>${value}</b><i style="width:${(100 * size).toFixed(1)}%"></i>` +
    (limit === undefined ? "" : `<u style="left:${(100 * limit).toFixed(1)}%"></u>`) + "</div>").join("");
}

const metres = (v: number) => v.toFixed(v < 100 ? 1 : 0) + " m";

// What the filter claims (2 sigma along its widest axis) against the real error, on one scale.
export function claim(t: Track, truth: ArrayLike<number>) {
  const claimed = 2 * Math.sqrt(eigen(t.cov)[0]);
  const error = Math.hypot(t.mean[0] - truth[0], t.mean[2] - truth[2], t.mean[4] - truth[4]);
  return { claimed, error };
}
export function claimBars(t: Track, truth: ArrayLike<number>) {
  const { claimed, error } = claim(t, truth), most = Math.max(claimed, error, 1e-9);
  return draw([
    { label: "Says it is within (2\u03c3)", value: metres(claimed), size: claimed / most, tone: "claim" },
    { label: "Is really off by", value: metres(error), size: error / most, tone: "truth" },
  ]);
}

// Average measurement surprise with its alert limit marked. Nothing for a track without a current score.
export function surpriseBar(t: Track) {
  if (t.flags & 6 || !Number.isFinite(t.avg) || !(t.limit > 0)) return "";
  const most = Math.max(t.avg, 1.6 * t.limit);
  return draw([{ label: "Surprise (ANIS)", value: t.avg.toFixed(1) + " / limit " + t.limit.toFixed(1),
    size: t.avg / most, tone: t.flags & 1 ? "bad" : "good", limit: t.limit / most }]);
}
