// What to draw for the detection overlay, shared by the WebGPU and Canvas renderers.
import { UNASSIGNED } from "./detections.ts";
import type { Frame } from "./history.ts";

/** The most detections drawn per scan: the line buffer and Canvas redraw stay bounded. */
export const MAX_DRAWN = 1024;

export type Mark = {
  /** Index in the scan, which is the detection's ID. */
  index: number;
  east: number;
  north: number;
  /** Height in metres, or 0 where the detection does not determine one (drawn on the ground plane). */
  up: number;
  /** The track of the shown tracker that used this detection, with its mean position. */
  link?: { id: number; east: number; north: number; up: number };
};

/**
 * Detections of a frame for one tracker. A detection without a finite east and north cannot be placed and is
 * left out; `link` is set only when the tracker used the detection in a row of this frame.
 */
export function detectionMarks(frame: Frame | undefined, side: number): Mark[] {
  const d = frame?.detections;
  if (!frame || !d) return [];
  const tracks = new Map(frame.tracks.map((t) => [t.id, t]));
  const marks: Mark[] = [];
  const links = d.links[Math.min(side, d.links.length - 1)];
  for (let i = 0; i < links.length && marks.length < MAX_DRAWN; i++) {
    const east = d.points[3 * i], north = d.points[3 * i + 1], up = d.points[3 * i + 2];
    if (!Number.isFinite(east) || !Number.isFinite(north)) continue;
    const track = links[i] === UNASSIGNED ? undefined : tracks.get(links[i]);
    marks.push({
      index: i, east, north, up: Number.isFinite(up) ? up : 0,
      link: track && { id: track.id, east: track.mean[0], north: track.mean[2], up: track.mean[4] },
    });
  }
  return marks;
}

/** A short description for the toggle's accessible name and tooltip. */
export function detectionSummary(frame: Frame | undefined, side: number) {
  const d = frame?.detections;
  if (!frame || !d) return "";
  const count = d.links[0].length;
  const linked = Array.from(d.links[Math.min(side, d.links.length - 1)]).filter((v) => v !== UNASSIGNED).length;
  const who = frame.pair ? "tracker " + (side ? "B" : "A") : "the tracker";
  return `${count} ${count === 1 ? "detection" : "detections"}, ${linked} used by ${who}${d.truncated ? " (scan cut at 4,096)" : ""}`;
}

/**
 * Record what a renderer submitted on the toggle: how many detections it drew and how many of them have a
 * link line. Tests read it because a WebGPU canvas cannot always be captured.
 */
export function noteDrawn(marks: readonly Mark[]) {
  const toggle = document.getElementById("detections");
  if (!toggle) return;
  toggle.dataset.drawn = String(marks.length);
  toggle.dataset.linked = String(marks.filter((m) => m.link).length);
}
