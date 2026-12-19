import { cam, dot, picks, pos } from "./camera.ts";
import { button, el } from "./dom.ts";
import { eigen } from "./frame.ts";
import type { Frame } from "./history.ts";
import { clean, isDemo, nameOf, trackLabels } from "./metadata.ts";
import { overlayLines, parseOverlays, style, type Line } from "./overlays.ts";
import { graticule, graticuleStep, parseOrigin, type Origin, type Tick } from "./ground.ts";
import { detectionMarks, noteDrawn } from "./detectionOverlay.ts";
import { parseSensors, type Sensor } from "./sensors.ts";
import { history, state } from "./state.ts";

// 18,724 segments cover the grid (1,830), the origin graticule and marker (<800), overlays (at most 4,096 points, so 4,096 segments, 8,192 for runways drawn double), 1,024 drops + diamonds + ticks (6,144) and selection (<700).
export const lines = new Float32Array(1024 * 1024 / 4);
// lineSize counts floats in lines. The first fixed floats are the grid.
export const scene = { lineSize: 0, fixed: 0 };
const blue = [0.25, 0.61, 0.77];
function line(
  a: number[],
  b: number[],
  alpha: number,
  color = blue,
) {
  lines.set(a, scene.lineSize);
  lines.set(color, scene.lineSize + 3);
  lines[scene.lineSize + 6] = alpha;
  lines.set(b, scene.lineSize + 7);
  lines.set(color, scene.lineSize + 10);
  lines[scene.lineSize + 13] = alpha;
  scene.lineSize += 14;
}
const corners = Array.from({ length: 4 }, () => [0, 0, 0]);
const tip = [0, 0, 0], nominal = [0.23, 0.9, 1], alertColor = [1, 0.67, 0.22], coast = [0.47, 0.61, 0.72];
function marker(t: Frame["tracks"][number], p: number[], pixel: number) {
  // Approximate the 2-sigma diameter using the widest coordinate axis.
  if (4 * Math.sqrt(Math.max(t.cov[0], t.cov[3], t.cov[5])) >= 7 * pixel) return;
  const color = t.flags & 2 ? coast : t.flags & 1 ? alertColor : nominal;
  const r = pixel * (t.flags & 2 ? 3 : 3.5);
  for (let i = 0; i < 3; i++) {
    corners[0][i] = p[i] + cam.right[i] * r;
    corners[1][i] = p[i] + cam.up[i] * r;
    corners[2][i] = p[i] - cam.right[i] * r;
    corners[3][i] = p[i] - cam.up[i] * r;
  }
  for (let i = 0; i < 4; i++) line(corners[i], corners[(i + 1) % 4], 1, color);
  const x = cam.right[0] * t.mean[1] + cam.right[1] * t.mean[3];
  const y = cam.up[0] * t.mean[1] + cam.up[1] * t.mean[3];
  const speed = Math.hypot(x, y);
  if (!speed) return;
  for (let i = 0; i < 3; i++)
    tip[i] = p[i] + (cam.right[i] * x + cam.up[i] * y) * 13 * pixel / speed;
  line(p, tip, 1, color);
}
function motion(t: Frame["tracks"][number]) {
  const { frames, cursor } = history;
  const p = pos(t.mean),
    velocity = [t.mean[1], t.mean[3], t.mean[5]];
  const projected = (dt: number) => p.map((v, i) => v + dt * velocity[i]);
  const frame = frames[cursor],
    index = frame.tracks.indexOf(t);
  const actual = frame.truth?.[index];
  if (state.showTruth && actual) {
    const violet = [0.9, 0.66, 1],
      center = pos(actual);
    line(center, p, 0.65, violet);
    for (let j = 0; j < 3; j++) {
      const left = center.slice(),
        high = center.slice();
      left[j] -= 42 * cam.range / 6550;
      high[j] += 42 * cam.range / 6550;
      line(left, high, 1, violet);
    }
    let end = center;
    for (let age = 1; state.trails && age <= Math.min(240, cursor); age++) {
      const previous = frames[cursor - age];
      const state =
        previous.truth?.[previous.tracks.findIndex((v) => v.id === t.id)];
      if (!state || previous.seq + age !== frame.seq) break;
      const start = pos(state);
      line(start, end, 0.95, violet);
      end = start;
    }
  }
  for (let i = 0; i < 12; i++)
    line(projected(i / 4), projected(i / 4 + 0.14), 0.95, [0.82, 0.95, 1]);
  if (!state.trails) return;
  let last = p;
  for (let age = 1; age <= Math.min(cursor, 240); age++) {
    const f = frames[cursor - age];
    if (f.seq + age !== frames[cursor].seq) break;
    const sample = f.tracks.find((v) => v.id === t.id);
    if (!sample) break;
    const point = pos(sample.mean);
    line(
      last,
      point,
      1 - age / 300,
      sample.flags & 1 ? [1, 0.65, 0.2] : [0.28, 1, 0.84],
    );
    last = point;
  }
}
function circle(x: number, y: number, z: number, r: number, alpha: number, color = blue) {
  const start = [x + r, y, z], end = [0, 0, z];
  for (let i = 1; i <= 192; i++) {
    end[0] = x + r * Math.cos((i * Math.PI) / 96);
    end[1] = y + r * Math.sin((i * Math.PI) / 96);
    line(start, end, alpha, color);
    start[0] = end[0];
    start[1] = end[1];
  }
}
let step = 0, gridOrigin = cam.origin;
// Graticule labels and the origin marker, rebuilt together with the grid.
let reference: { origin: Origin; ticks: Tick[] } | undefined, groundRaw: unknown, sensorRaw: unknown, overlayRaw: unknown;
let overlays: Line[] = [];
let sensors: Sensor[] = [];
const graticuleColor = [0.52, 0.66, 0.74], markerColor = [0.85, 0.96, 1];
function updateGrid() {
  const meta = state.recorded ? state.fileMetadata : state.liveMetadata;
  const rawOrigin = meta.origin;
  const rawSensors = meta.sensors ?? meta.measurement_model;
  const changed = rawOrigin !== groundRaw || rawSensors !== sensorRaw || meta.overlays !== overlayRaw;
  groundRaw = rawOrigin;
  if (rawSensors !== sensorRaw) sensors = parseSensors(meta);
  sensorRaw = rawSensors;
  overlayRaw = meta.overlays;
  const raw = cam.range / 65.5;
  const unit = 10 ** Math.floor(Math.log10(raw));
  const next = unit * (raw < 1.5 * unit ? 1 : raw < 3.5 * unit ? 2 : raw < 7.5 * unit ? 5 : 10);
  // Keep a stable grid while panning until the focus approaches its edge.
  if (Math.max(Math.abs(cam.target[0] - cam.origin[0]), Math.abs(cam.target[1] - cam.origin[1])) > 20 * next)
    cam.origin = [cam.target[0], cam.target[1], 0];
  if (next === step && gridOrigin === cam.origin && !changed) return false;
  step = next;
  gridOrigin = cam.origin;
  const [x, y] = cam.origin, half = 25 * step;
  scene.lineSize = 0;
  for (let i = -25; i <= 25; i++) {
    const alpha = i === 0 ? 0.62 : i % 5 === 0 ? 0.28 : 0.09;
    line([x+i*step, y-half, 0], [x+i*step, y+half, 0], alpha);
    line([x-half, y+i*step, 0], [x+half, y+i*step, 0], alpha);
  }
  for (let i = 1; i <= 4; i++) circle(x, y, i * 2.5 * step, 5 * step, 0.15);
  for (let i = 1; i <= 5; i++) circle(x, y, 0, i * 5 * step, 0.22);
  const origin = parseOrigin(rawOrigin);
  reference = undefined;
  if (origin) {
    const box = { xmin: x - half, xmax: x + half, ymin: y - half, ymax: y + half };
    const { segments, ticks } = graticule(origin, box, graticuleStep(box, origin.lat));
    for (const [x0, y0, x1, y1] of segments) line([x0, y0, 0], [x1, y1, 0], 0.2, graticuleColor);
    // A cross inside a ring marks the origin, sized from the grid so it stays visible at any zoom.
    const r = 0.4 * step;
    line([-r, 0, 0], [r, 0, 0], 0.8, markerColor);
    line([0, -r, 0], [0, r, 0], 0.8, markerColor);
    circle(0, 0, 0, r / 2, 0.8, markerColor);
    reference = { origin, ticks };
  }
  // Overlays sit under the tracks. A line wider than 2 px is drawn as two lines either side of its path.
  overlays = overlayLines(parseOverlays(overlayRaw, origin), origin);
  for (const { kind, xy } of overlays) {
    const { rgb, alpha, width } = style[kind];
    for (let i = 1; i < xy.length; i++) {
      const [x0, y0] = xy[i - 1], [x1, y1] = xy[i], d = Math.hypot(x1 - x0, y1 - y0) || 1;
      for (const k of width > 2 ? [-1, 1] : [0]) {
        const ox = (-(y1 - y0) / d) * k * 0.08 * step, oy = ((x1 - x0) / d) * k * 0.08 * step;
        line([x0 + ox, y0 + oy, 0], [x1 + ox, y1 + oy, 0], alpha, rgb);
      }
    }
  }
  // Sensor marker: a triangle at the measured height with a drop line to the ground. Position only.
  const sensorColor = [1, 0.84, 0.4], r = 0.3 * step;
  for (const { x: sx, y: sy, z: sz } of sensors) {
    const top = [sx, sy + r, sz], left = [sx - r, sy - r, sz], right = [sx + r, sy - r, sz];
    line(top, left, 0.95, sensorColor);
    line(left, right, 0.95, sensorColor);
    line(right, top, 0.95, sensorColor);
    line([sx, sy, 0], [sx, sy, sz], 0.5, sensorColor);
  }
  scene.fixed = scene.lineSize;
  const km = half >= 500, width = +(2 * half / (km ? 1000 : 1)).toPrecision(3);
  el("extent").textContent = `${width} × ${width} ${km ? "KM" : "M"}`;
  return true;
}

export const values = new Float32Array(12 * 1024);
export const tracks: Frame["tracks"] = [];
const p = [0, 0, 0], ground = [0, 0, 0], v = [0, 0, 0];
const occupied = new Set<number>();
let lastTags = "";

// Fill lines, values and the label overlay for the selected frame.
// Returns how many floats of values to upload and whether the grid changed.
// frame is undefined until the first frame arrives.
export function buildScene(frame: Frame | undefined, focus: Frame["tracks"][number] | undefined,
    w: number, h: number, eye: number[], forward: number[], focal: number) {
  const depth = (m: ArrayLike<number>) =>
    m[0] * forward[0] + m[2] * forward[1] + m[4] * forward[2];
  tracks.length = frame?.tracks.length ?? 0;
  if (frame) for (let i = 0; i < tracks.length; i++) tracks[i] = frame.tracks[i];
  tracks.sort((x, y) => depth(y.mean) - depth(x.mean));
  let offset = 0;
  const gridChanged = updateGrid();
  scene.lineSize = scene.fixed;
  if (focus) motion(focus);
  picks.size = 0;
  let tags = "";
  const eyeDepth = dot(eye, forward);
  const showMarkers = !isDemo() || cam.range > 6550;
  const showLabels = state.labelChoice ?? (!!trackLabels() && tracks.length <= 80);
  button("labels").ariaPressed = String(showLabels);
  occupied.clear();
  function label(p: number[], text: string, id?: number, radius = 0, secondary = false, always = false) {
    for (let i = 0; i < 3; i++) v[i] = p[i] - eye[i];
    const z = dot(v, forward);
    if (z <= 0) return;
    const x = w / 2 + (dot(v, cam.right) * focal) / z,
      y = h / 2 - (dot(v, cam.up) * focal) / z;
    if (id !== undefined) {
      picks.points[picks.size++] = x;
      picks.points[picks.size++] = y;
      picks.points[picks.size++] = id;
    }
    if (!text) return;
    const top = y - 18 - (radius * focal) / z;
    if ((showLabels || always) && x > -300 && x < w && top > -30 && top < h) {
      // Reserve small cells for the selected tag and scene annotations first.
      const left = Math.floor((x + 10) / 16);
      const end = Math.ceil((x + 10 + text.length * 7 + (secondary ? 0 : 28)) / 16);
      const row = Math.floor((top - (secondary ? 0 : 11)) / 8);
      const bottom = Math.ceil((top + 13) / 8);
      for (let j = row; j < bottom; j++)
        for (let i = left; i < end; i++)
          if (secondary && occupied.has(j * 65536 + i)) return;
      for (let j = row; j < bottom; j++)
        for (let i = left; i < end; i++) occupied.add(j * 65536 + i);
    } else if (secondary) return;
    tags +=
      '<span class="' +
      (secondary ? "track" : id !== undefined ? "selected" : "") +
      '" style="left:' +
      (x + 10) +
      "px;top:" +
      top +
      'px">' +
      text.replaceAll("&", "&amp;").replaceAll("<", "&lt;") +
      "</span>";
  }
  label([cam.origin[0], cam.origin[1] + 25 * step, 0], "N ↑");
  label([cam.origin[0] + 25 * step, cam.origin[1], 0], "E →");
  if (reference) label([0, 0, 0], clean(reference.origin.name ?? "") || "ORIGIN");
  for (const o of overlays) if (o.name) label([...o.xy[0], 0], clean(o.name, 40), undefined, 0, true, true);
  for (const sensor of sensors) label([sensor.x, sensor.y, sensor.z], "\u25b2 " + (clean(sensor.name ?? "") || "SENSOR"));
  const actual = focus && frame?.truth?.[frame.tracks.indexOf(focus)];
  if (state.showTruth && actual) {
    const truth = pos(actual);
    label(truth, "✛ TRUTH");
  }
  if (focus) {
    const center = pos(focus.mean);
    label(center, nameOf(focus.id) + " · " + Math.round(center[2]) + " m",
      focus.id, 3 * Math.sqrt(eigen(focus.cov)[0]));
  }
  for (const t of tracks) {
    ground[0] = p[0] = t.mean[0];
    ground[1] = p[1] = t.mean[2];
    p[2] = t.mean[4];
    const active = t.id === state.selected;
    values.set(p, offset);
    values[offset + 3] = t.flags & 3;
    values.set(t.lower, offset + 4);
    offset += 12;
    line(ground, p, active ? 0.88 : 0.32);
    if (active) circle(p[0], p[1], 0, 90 * cam.range / 6550, 0.9);
    if (showMarkers) marker(t, p, (depth(t.mean) - eyeDepth) / focal);
    if (!active) label(p, showLabels ? nameOf(t.id) : "", t.id, 0, true);
  }
  // Detections: a diamond where a tracker used the detection, an X where it did not, and a line to that track.
  const marks = state.showDetections ? detectionMarks(frame, Number(state.ukf && !!frame?.pair)) : [];
  noteDrawn(marks);
  {
    const used = [0.45, 0.95, 0.62], unused = [1, 0.55, 0.35], r = 0.012 * cam.range;
    for (const m of marks) {
      const at = [m.east, m.north, m.up], color = m.link ? used : unused;
      if (m.link) {
        line([m.east, m.north - r, m.up], [m.east + r, m.north, m.up], 0.95, color);
        line([m.east + r, m.north, m.up], [m.east, m.north + r, m.up], 0.95, color);
        line([m.east, m.north + r, m.up], [m.east - r, m.north, m.up], 0.95, color);
        line([m.east - r, m.north, m.up], [m.east, m.north - r, m.up], 0.95, color);
        line(at, [m.link.east, m.link.north, m.link.up], 0.55, color);
      } else {
        line([m.east - r, m.north - r, m.up], [m.east + r, m.north + r, m.up], 0.95, color);
        line([m.east - r, m.north + r, m.up], [m.east + r, m.north - r, m.up], 0.95, color);
      }
    }
  }
  // Graticule labels yield to track labels and don't depend on the Labels toggle.
  if (reference) for (const t of reference.ticks) label([t.x, t.y, 0], t.text, undefined, 0, true, true);
  if (tags !== lastTags) el("tags").innerHTML = lastTags = tags;
  return { offset, gridChanged };
}
