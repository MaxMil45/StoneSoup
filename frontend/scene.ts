import { cam, dot, picks, pos } from "./camera.ts";
import { button, el } from "./dom.ts";
import { ellipse2d } from "./ellipse.ts";
import { eigen } from "./frame.ts";
import type { Frame } from "./history.ts";
import { clean, isDemo, nameOf, trackLabels } from "./metadata.ts";
import { overlayLines, parseOverlays, style, type Line } from "./overlays.ts";
import { graticule, graticuleStep, parseOrigin, type Origin, type Tick } from "./ground.ts";
import { detectionMarks, noteDrawn } from "./detectionOverlay.ts";
import { parseSensors, type Sensor } from "./sensors.ts";
import { createDomLabelMetrics, createLabelPlacer, firstInView, renderLabelTags, type LabelKind, type LabelSpec } from "./labels.ts";
import { history, state } from "./state.ts";

// 18,724 segments cover the grid (1,162), the origin graticule and marker (<800), overlays (at most 4,096 points, so 4,096 segments, 8,192 for runways drawn double), 1,024 drops + diamonds + ticks (6,144), selection (<700) and 64 alert brackets (1,024). Up to 64 tracks also get a 48-segment ground footprint, in the room the other drops leave.
export const lines = new Float32Array(1024 * 1024 / 4);
// lineSize counts floats in lines. The first fixed floats are the grid, which fades out at reach metres.
export const scene = { lineSize: 0, fixed: 0, reach: 1 };
const blue = [0.3, 0.62, 0.78];
// alpha above 1 draws a double-width line with alpha - 1, and below 0 a grid line that fades with distance.
function line(
  a: number[],
  b: number[],
  alpha: number,
  color = blue,
) {
  if (scene.lineSize + 14 > lines.length) return;
  lines.set(a, scene.lineSize);
  lines.set(color, scene.lineSize + 3);
  lines[scene.lineSize + 6] = alpha;
  lines.set(b, scene.lineSize + 7);
  lines.set(color, scene.lineSize + 10);
  lines[scene.lineSize + 13] = alpha;
  scene.lineSize += 14;
}
const corners = Array.from({ length: 4 }, () => [0, 0, 0]);
const tip = [0, 0, 0], nominal = [0.23, 0.9, 1], alertColor = [1, 0.5, 0.14], coast = [0.47, 0.61, 0.72];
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
  for (let i = 0; i < 4; i++) line(corners[i], corners[(i + 1) % 4], 2, color);
  const x = cam.right[0] * t.mean[1] + cam.right[1] * t.mean[3];
  const y = cam.up[0] * t.mean[1] + cam.up[1] * t.mean[3];
  const speed = Math.hypot(x, y);
  if (!speed) return;
  for (let i = 0; i < 3; i++)
    tip[i] = p[i] + (cam.right[i] * x + cam.up[i] * y) * 13 * pixel / speed;
  line(p, tip, 1, color);
}
// Four arcs that face the viewer around an alerting volume. A marker, never smaller than 15 px: it stands outside
// 3 sigma and its size says nothing about the covariance.
function brackets(t: Frame["tracks"][number], p: number[], pixel: number) {
  const r = Math.max(15 * pixel, 3.3 * Math.sqrt(eigen(t.cov)[0]));
  const at = (angle: number) => p.map((v, i) => v + r * (cam.right[i] * Math.cos(angle) + cam.up[i] * Math.sin(angle)));
  for (let k = 0; k < 16; k++) {
    const from = ((k >> 2) + 0.27) * Math.PI / 2 + ((k & 3) * 0.46 * Math.PI) / 8;
    line(at(from), at(from + (0.46 * Math.PI) / 8), 2, alertColor);
  }
}
// The 2 sigma east/north ellipse of a track on the ground plane: the same covariance, seen from above.
function footprint(t: Frame["tracks"][number], alpha: number, color: number[], pixel: number) {
  const { major, minor, angle } = ellipse2d(t.cov);
  if (2 * major < 5 * pixel) return false;
  const c = Math.cos(angle), s = Math.sin(angle);
  const at = (i: number) => {
    const u = 2 * major * Math.cos((i * Math.PI) / 24), w = 2 * minor * Math.sin((i * Math.PI) / 24);
    return [t.mean[0] + c * u - s * w, t.mean[2] + s * u + c * w, 0];
  };
  for (let i = 0; i < 48; i++) line(at(i), at(i + 1), alpha, color);
  return true;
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
    const violet = [0.87, 0.6, 1],
      center = pos(actual);
    line(center, p, 1.8, violet);
    for (let j = 0; j < 3; j++) {
      const left = center.slice(),
        high = center.slice();
      left[j] -= 0.011 * cam.range;
      high[j] += 0.011 * cam.range;
      line(left, high, 2, violet);
    }
    let end = center;
    for (let age = 1; state.trails && age <= Math.min(240, cursor); age++) {
      const previous = frames[cursor - age];
      const state =
        previous.truth?.[previous.tracks.findIndex((v) => v.id === t.id)];
      if (!state || previous.seq + age !== frame.seq) break;
      const start = pos(state);
      line(start, end, 1.8, violet);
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
      1.95 - age / 300,
      sample.flags & 1 ? alertColor : [0.28, 1, 0.84],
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
let step = 0, gridOrigin = cam.origin, gridCentre = [0, 0];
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
  // Grid lines sit on round coordinates. The ones through east 0 and north 0 are drawn strongest.
  const [x, y] = cam.origin.map((v) => Math.round(v / (5 * step)) * 5 * step), half = 25 * step;
  gridCentre = [x, y];
  scene.reach = 2 * half;
  scene.lineSize = 0;
  for (let i = -50; i <= 50; i++) {
    const a = x + i * step, b = y + i * step, major = i % 5 === 0 ? 0.3 : 0.12;
    line([a, y - 2 * half, 0], [a, y + 2 * half, 0], Math.abs(a) < step / 2 ? -0.75 : -major);
    line([x - 2 * half, b, 0], [x + 2 * half, b, 0], Math.abs(b) < step / 2 ? -0.75 : -major);
  }
  for (let i = 1; i <= 5; i++) circle(x, y, 0, i * 5 * step, -0.2);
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
  el("extent").textContent = "Grid " + (step >= 1000 ? step / 1000 + " km" : step + " m");
  return true;
}

export const values = new Float32Array(12 * 1024);
export const tracks: Frame["tracks"] = [];
const p = [0, 0, 0], ground = [0, 0, 0], v = [0, 0, 0];
const placer = createLabelPlacer();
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
  const labelSpecs: LabelSpec[] = [];
  const eyeDepth = dot(eye, forward);
  const showMarkers = !isDemo() || cam.range > 6550;
  const showLabels = state.labelChoice ?? (!!trackLabels() && tracks.length <= 80);
  button("labels").ariaPressed = String(showLabels);
  let bracketed = 0;
  function label(p: number[], text: string, key: string, id?: number, radius = 0, secondary = false, always = false, kind: LabelKind = "", priority?: number) {
    for (let i = 0; i < 3; i++) v[i] = p[i] - eye[i];
    const z = dot(v, forward);
    if (z <= 0) return;
    const x = w / 2 + cam.shift[0] + (dot(v, cam.right) * focal) / z;
    const y = h / 2 - cam.shift[1] - (dot(v, cam.up) * focal) / z;
    if (id !== undefined) {
      picks.points[picks.size++] = x;
      picks.points[picks.size++] = y;
      picks.points[picks.size++] = id;
    }
    if (!text) return;
    if (secondary && !showLabels && !always) return;
    const cls: LabelKind = kind || (secondary ? "track" : id !== undefined ? "selected" : "");
    const rOff = (radius * focal) / z;
    labelSpecs.push({
      key,
      text,
      x,
      y,
      ox: cls === "selected" ? 19 : 10,
      oy: (cls === "selected" ? -29 : -18) - rOff,
      cls,
      priority: priority ?? (cls === "selected" ? 4 : cls === "real" ? 3 : secondary ? 0 : 1),
    });
  }
  label([gridCentre[0], gridCentre[1] + 25 * step, 0], "N ↑", "axis:N");
  label([gridCentre[0] + 25 * step, gridCentre[1], 0], "E →", "axis:E");
  if (reference) label([0, 0, 0], clean(reference.origin.name ?? "") || "ORIGIN", "origin");
  for (let oi = 0; oi < overlays.length; oi++) {
    const o = overlays[oi];
    if (!o.name) continue;
    // Name a long line where it enters the picture: its first point may be far outside.
    const at = firstInView(o.xy, ([e, n]) => {
      const d = [e - eye[0], n - eye[1], -eye[2]], z = dot(d, forward);
      return [(w / 2 + cam.shift[0]) * z + dot(d, cam.right) * focal, (h / 2 - cam.shift[1]) * z - dot(d, cam.up) * focal, z];
    }, w, h);
    if (at) label([...at, 0], clean(o.name, 40), "o:" + oi, undefined, 0, true, true);
  }
  for (let si = 0; si < sensors.length; si++) {
    const sensor = sensors[si];
    label([sensor.x, sensor.y, sensor.z], "\u25b2 " + (clean(sensor.name ?? "") || "SENSOR"), "s:" + si, undefined, 0, false, false, "", 2);
  }
  const actual = focus && frame?.truth?.[frame.tracks.indexOf(focus)];
  if (state.showTruth && actual) {
    const truth = pos(actual);
    if (state.touring) {
      const estimate = pos(focus.mean), error = Math.hypot(...truth.map((x, i) => x - estimate[i]));
      const apart = error > 0.2 * cam.range;
      label(truth, "True position", "truth", undefined, apart ? 0 : -0.03 * cam.range, false, false, "real", 3);
      if (apart) label(truth.map((x, i) => 0.9 * x + 0.1 * estimate[i]), Math.round(error) + " m off", "truth-err", undefined, -0.1 * cam.range, false, false, "real", 2);
    } else label(truth, "✛ TRUTH", "truth", undefined, 0, false, false, "real", 3);
  }
  if (focus) {
    const center = pos(focus.mean);
    label(center, state.touring ? "Tracker's estimate" : nameOf(focus.id) + " · " + Math.round(center[2]) + " m",
      "focus", focus.id, (state.touring && focus.flags & 1 ? 4.5 : 3) * Math.sqrt(eigen(focus.cov)[0]), false, false, "selected", 4);
  }
  for (const t of tracks) {
    ground[0] = p[0] = t.mean[0];
    ground[1] = p[1] = t.mean[2];
    p[2] = t.mean[4];
    const active = t.id === state.selected;
    values.set(p, offset);
    values[offset + 3] = (t.flags & 3) + (active ? 4 : 0);
    values.set(t.lower, offset + 4);
    offset += 12;
    const pixel = (depth(t.mean) - eyeDepth) / focal, alert = (t.flags & 3) === 1;
    const color = alert ? alertColor : blue;
    line(ground, p, active || alert ? 0.88 : 0.4, color);
    const footed = tracks.length <= 64 && footprint(t, active ? 1.75 : 0.5, color, pixel);
    if (active && !footed) circle(p[0], p[1], 0, 0.0137 * cam.range, 0.9, color);
    if (showMarkers) marker(t, p, pixel);
    if (alert && pixel > 0 && bracketed++ < 64) brackets(t, p, pixel);
    if (!active) label(p, showLabels ? nameOf(t.id) : "", "t:" + t.id, t.id, 0, true);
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
  if (reference) for (let gi = 0; gi < reference.ticks.length; gi++) {
    const t = reference.ticks[gi];
    label([t.x, t.y, 0], t.text, "g:" + gi, undefined, 0, true, true);
  }
  const tagsEl = el("tags");
  const tags = labelSpecs.length
    ? renderLabelTags(placer.place(labelSpecs, w, h, createDomLabelMetrics(tagsEl)))
    : (placer.reset(), "");
  if (tags !== lastTags) tagsEl.innerHTML = lastTags = tags;
  return { offset, gridChanged };
}
