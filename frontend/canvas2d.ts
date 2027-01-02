import { cam, follow, picks, pos } from "./camera.ts";
import { type ViewerRenderer } from "./controller.ts";
import { button, canvas, el, height, showScale } from "./dom.ts";
import { ellipse2d, type Ellipse2D } from "./ellipse.ts";
import { detectionMarks, noteDrawn } from "./detectionOverlay.ts";
import { parseSensors } from "./sensors.ts";
import { overlayLines, parseOverlays, style, type Line } from "./overlays.ts";
import { graticule, graticuleStep, parseOrigin, type Origin } from "./ground.ts";
import { type Frame } from "./history.ts";
import { clean, isDemo, nameOf, trackLabels } from "./metadata.ts";
import { createDomLabelMetrics, createLabelPlacer, firstInView, renderLabelTags, type LabelKind, type LabelSpec } from "./labels.ts";
import { history, state } from "./state.ts";

export { ellipse2d, type Ellipse2D };

function niceStep(span: number) {
  const raw = Math.max(1e-3, span / 8);
  const p = 10 ** Math.floor(Math.log10(raw));
  for (const m of [1, 2, 5, 10]) if (m * p >= raw) return m * p;
  return p * 10;
}

export function createCanvas2DRenderer(): ViewerRenderer {
  const ctx = canvas.getContext("2d");
  if (!ctx) {
    throw Error(
      "WebGPU and Canvas 2D are unavailable in this browser · Use Chrome, Edge, Firefox or Safari",
    );
  }
  const placer = createLabelPlacer();
  let lastTags = "";
  let dirty = true;
  let lastFrame: Frame | undefined;
  let lastCursor = -1;
  let lastSelected = NaN;
  let lastRange = NaN;
  let lastTx = NaN, lastTy = NaN, lastTz = NaN;
  let lastSx = NaN, lastSy = NaN;
  let lastW = 0, lastH = 0, lastDpr = 0;
  let lastTruth = state.showTruth, lastDetections = state.showDetections;
  let lastTrails = state.trails, lastFollow = state.following;
  let lastCvd = state.cvdPalette, lastTouring = state.touring;
  let lastLabelChoice = state.labelChoice;
  let lastLight = false;
  let lastMeta: unknown;
  let rawOrigin: unknown, cachedOrigin: Origin | undefined;
  let rawOverlay: unknown, cachedOverlays: Line[] = [];
  let rawSensors: unknown, cachedSensors: ReturnType<typeof parseSensors> = [];

  return {
    render(frame: Frame | undefined, _now: number, forceScene: boolean) {
      if (forceScene) dirty = true;
      const w = canvas.clientWidth,
        h = canvas.clientHeight,
        dpr = devicePixelRatio || 1;
      if (!w || !h) return;

      const light = typeof matchMedia === "function" && matchMedia("(prefers-color-scheme: light)").matches;
      const meta = state.recorded ? state.fileMetadata : state.liveMetadata;
      const focus = frame?.tracks.find((t) => t.id === state.selected);
      if (state.following && focus && (frame !== lastFrame || state.following !== lastFollow || state.selected !== lastSelected)) {
        cam.target = pos(focus.mean);
      }

      if (
        !dirty &&
        frame === lastFrame &&
        history.cursor === lastCursor &&
        state.selected === lastSelected &&
        cam.range === lastRange &&
        cam.target[0] === lastTx &&
        cam.target[1] === lastTy &&
        cam.target[2] === lastTz &&
        cam.shift[0] === lastSx &&
        cam.shift[1] === lastSy &&
        w === lastW &&
        h === lastH &&
        dpr === lastDpr &&
        state.showTruth === lastTruth &&
        state.showDetections === lastDetections &&
        state.trails === lastTrails &&
        state.following === lastFollow &&
        state.cvdPalette === lastCvd &&
        state.touring === lastTouring &&
        state.labelChoice === lastLabelChoice &&
        light === lastLight &&
        meta === lastMeta
      ) {
        return;
      }

      const pw = Math.round(w * dpr),
        ph = Math.round(h * dpr);
      if (canvas.width !== pw || canvas.height !== ph) {
        canvas.width = pw;
        canvas.height = ph;
      }

      // Top-down East/North basis so drag/keyboard pan and zoom work naturally.
      cam.right = [1, 0, 0];
      cam.up = [0, 1, 0];

      const spanM = Math.max(10, cam.range * 1.15);
      const scale = Math.min(w, h) / spanM; // CSS pixels per metre
      showScale(scale);
      const cx = w / 2 + cam.shift[0],
        cy = h / 2 - cam.shift[1];
      const toX = (east: number) => cx + (east - cam.target[0]) * scale;
      const toY = (north: number) => cy - (north - cam.target[1]) * scale;

      const bg = light ? "#f3f7fa" : "#08121c";
      const gridColor = light ? "rgba(36, 66, 86, 0.14)" : "rgba(64, 155, 196, 0.18)";
      const axisColor = light ? "rgba(36, 66, 86, 0.35)" : "rgba(102, 230, 218, 0.35)";
      const nominal = state.cvdPalette
        ? (light ? "#005b96" : "#56b4e9")
        : (light ? "#006666" : "#66e6da");
      const alertColor = state.cvdPalette
        ? (light ? "#9a5700" : "#e69f00")
        : (light ? "#9e4a00" : "#ffc06a");
      const coastColor = light ? "#5e7586" : "#789cb8";
      const truthColor = state.cvdPalette
        ? (light ? "#882255" : "#cc79a7")
        : (light ? "#732688" : "#e2b6ff");

      ctx.save();
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.fillStyle = bg;
      ctx.fillRect(0, 0, w, h);

      // Adaptive metric East/North grid.
      const halfW = w / (2 * scale),
        halfH = h / (2 * scale);
      const midE = cam.target[0] - cam.shift[0] / scale, midN = cam.target[1] - cam.shift[1] / scale;
      const minE = midE - halfW,
        maxE = midE + halfW;
      const minN = midN - halfH,
        maxN = midN + halfH;
      const step = niceStep(Math.max(halfW, halfH) * 2);
      el("extent").textContent = "Grid " + (step >= 1000 ? step / 1000 + " km" : step + " m");

      ctx.strokeStyle = gridColor;
      ctx.lineWidth = 1;
      ctx.beginPath();
      // niceStep spans at most eight intervals. Bound the count even when
      // adding a grid step at a large world coordinate would round back to itself.
      for (let i = 0; i < 12; i++) {
        const e = (Math.ceil(minE / step) + i) * step;
        if (e > maxE) break;
        const x = toX(e);
        ctx.moveTo(x, 0);
        ctx.lineTo(x, h);
      }
      for (let i = 0; i < 12; i++) {
        const n = (Math.ceil(minN / step) + i) * step;
        if (n > maxN) break;
        const y = toY(n);
        ctx.moveTo(0, y);
        ctx.lineTo(w, y);
      }
      ctx.stroke();

      // Draw E/N axes through origin.
      ctx.strokeStyle = axisColor;
      ctx.beginPath();
      ctx.moveTo(toX(0), 0);
      ctx.lineTo(toX(0), h);
      ctx.moveTo(0, toY(0));
      ctx.lineTo(w, toY(0));
      ctx.stroke();

      // Cache parsed origin, overlays and sensors while metadata stays the same.
      const nextOrigin = meta.origin;
      const originChanged = nextOrigin !== rawOrigin;
      if (originChanged) {
        rawOrigin = nextOrigin;
        cachedOrigin = parseOrigin(rawOrigin);
      }
      const origin = cachedOrigin;
      const labelSpecs: LabelSpec[] = [];
      const addLabel = (key: string, text: string, x: number, y: number, ox = 0, oy = 0, cls: LabelKind = "track", priority = 0, color?: string) =>
        labelSpecs.push({ key, text, x, y, ox, oy, cls, priority, color });
      if (origin) {
        const box = { xmin: minE, xmax: maxE, ymin: minN, ymax: maxN };
        const degStep = graticuleStep(box, origin.lat);
        const grat = graticule(origin, box, degStep);
        ctx.strokeStyle = light ? "rgba(0, 102, 102, 0.28)" : "rgba(102, 230, 218, 0.25)";
        ctx.beginPath();
        for (const [x0, y0, x1, y1] of grat.segments) {
          ctx.moveTo(toX(x0), toY(y0));
          ctx.lineTo(toX(x1), toY(y1));
        }
        ctx.stroke();
        // Origin ring and marker.
        const ox = toX(0), oy = toY(0);
        ctx.strokeStyle = nominal;
        ctx.beginPath();
        ctx.arc(ox, oy, 8, 0, Math.PI * 2);
        ctx.stroke();
        addLabel("origin", clean(origin.name ?? "") || "ORIGIN", ox, oy, 10, -8, "track", 1);
        grat.ticks.forEach((tick, gi) => addLabel("g:" + gi, clean(tick.text), toX(tick.x), toY(tick.y)));
      }

      // Overlays under the tracks: runways heaviest, the coast in its own hue.
      if (originChanged || meta.overlays !== rawOverlay) {
        rawOverlay = meta.overlays;
        cachedOverlays = overlayLines(parseOverlays(rawOverlay, origin), origin);
      }
      cachedOverlays.forEach(({ kind, name, xy }, oi) => {
        const { rgb, alpha, width } = style[kind];
        ctx.strokeStyle = `rgba(${rgb.map((v) => Math.round(v * 255 * (light ? 0.55 : 1)))},${alpha})`;
        ctx.lineWidth = width;
        ctx.beginPath();
        xy.forEach(([e, n], i) => (i ? ctx.lineTo(toX(e), toY(n)) : ctx.moveTo(toX(e), toY(n))));
        ctx.stroke();
        // Name a long line where it enters the picture: its first point may be far outside.
        const at = name && firstInView(xy, ([e, n]) => [toX(e), toY(n), 1], w, h);
        if (at) addLabel("o:" + oi, clean(name), toX(at[0]), toY(at[1]));
      });
      ctx.lineWidth = 1;

      // Sensor markers: position only, so no coverage is drawn.
      const nextSensors = meta.sensors ?? meta.measurement_model;
      if (nextSensors !== rawSensors) {
        rawSensors = nextSensors;
        cachedSensors = parseSensors(meta);
      }
      cachedSensors.forEach((sensor, si) => {
        const sx = toX(sensor.x), sy = toY(sensor.y);
        ctx.strokeStyle = nominal;
        ctx.beginPath();
        ctx.moveTo(sx, sy - 8);
        ctx.lineTo(sx - 7, sy + 6);
        ctx.lineTo(sx + 7, sy + 6);
        ctx.closePath();
        ctx.stroke();
        addLabel("s:" + si, clean(sensor.name ?? "") || "SENSOR", sx, sy, 10, -8, "track", 2);
      });

      picks.size = 0;
      const tracks = frame?.tracks ?? [];
      const showLabels = state.labelChoice ?? (!!trackLabels() && tracks.length <= 80);
      button("labels").ariaPressed = String(showLabels);

      // Selected track trail + 3 s velocity projection.
      if (frame && focus) {
        const fx = toX(focus.mean[0]), fy = toY(focus.mean[2]);
        if (state.trails) {
          ctx.strokeStyle = nominal;
          ctx.lineWidth = 1.4;
          ctx.globalAlpha = 0.55;
          ctx.beginPath();
          let started = false;
          for (let i = history.cursor, age = 0; i >= 0 && age < 240; i--, age++) {
            const f = history.frames[i];
            if (f.seq + age !== frame.seq) break;
            const row = f.tracks.find((r) => r.id === focus.id);
            if (!row) break;
            const px = toX(row.mean[0]), py = toY(row.mean[2]);
            if (!started) {
              ctx.moveTo(px, py);
              started = true;
            } else {
              ctx.lineTo(px, py);
            }
          }
          ctx.stroke();
          ctx.globalAlpha = 1;
        }
        // 3 s velocity projection dashed line.
        ctx.save();
        ctx.setLineDash([4, 4]);
        ctx.strokeStyle = light ? "#243642" : "#e6f5ff";
        ctx.lineWidth = 1.2;
        ctx.beginPath();
        ctx.moveTo(fx, fy);
        ctx.lineTo(toX(focus.mean[0] + 3 * focus.mean[1]), toY(focus.mean[2] + 3 * focus.mean[3]));
        ctx.stroke();
        ctx.restore();
      }

      // Draw every track's 2-sigma and 1-sigma east/north marginal ellipse (with cross-covariance).
      for (let i = 0; i < tracks.length; i++) {
        const t = tracks[i];
        const x = toX(t.mean[0]),
          y = toY(t.mean[2]);
        picks.points[picks.size++] = x;
        picks.points[picks.size++] = y;
        picks.points[picks.size++] = t.id;

        const isSelected = t.id === state.selected;
        const isCoast = (t.flags & 2) !== 0;
        const isAlert = !isCoast && (t.flags & 1) !== 0;
        const stroke = isCoast ? coastColor : isAlert ? alertColor : nominal;
        const { major, minor, angle } = ellipse2d(t.cov);
        const rx2 = Math.max(2.5, 2 * major * scale);
        const ry2 = Math.max(2.5, 2 * minor * scale);
        const rx1 = Math.max(1.2, major * scale);
        const ry1 = Math.max(1.2, minor * scale);

        ctx.save();
        ctx.translate(x, y);
        // Canvas Y points South (-North), so negate mathematical CCW angle.
        ctx.rotate(-angle);
        ctx.fillStyle = stroke;
        ctx.globalAlpha = isSelected ? 0.34 : isCoast ? 0.14 : 0.22;
        ctx.beginPath();
        ctx.ellipse(0, 0, rx2, ry2, 0, 0, Math.PI * 2);
        ctx.fill();

        ctx.globalAlpha = isSelected ? 0.95 : isCoast ? 0.55 : 0.8;
        ctx.strokeStyle = stroke;
        ctx.lineWidth = isSelected ? 2 : 1.2;
        if (isCoast) ctx.setLineDash([3, 3]);
        ctx.beginPath();
        ctx.ellipse(0, 0, rx2, ry2, 0, 0, Math.PI * 2);
        ctx.stroke();

        // 1-sigma inner contour.
        ctx.globalAlpha = isSelected ? 0.7 : 0.4;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.ellipse(0, 0, rx1, ry1, 0, 0, Math.PI * 2);
        ctx.stroke();
        ctx.restore();

        // Centre dot, or the alert's diamond, so an alert does not rest on colour alone.
        ctx.fillStyle = stroke;
        ctx.beginPath();
        if (isAlert) {
          const r = isSelected ? 7 : 5;
          ctx.moveTo(x, y - r);
          ctx.lineTo(x + r, y);
          ctx.lineTo(x, y + r);
          ctx.lineTo(x - r, y);
        } else ctx.arc(x, y, isSelected ? 3.5 : 2.2, 0, Math.PI * 2);
        ctx.fill();

        // Ground truth overlay for selected track (or all matched tracks when truth enabled).
        const truth = state.showTruth ? frame?.truth?.[i] : undefined;
        if (truth && isSelected) {
          const tx = toX(truth[0]),
            ty = toY(truth[2]);
          ctx.strokeStyle = truthColor;
          ctx.lineWidth = 1.5;
          ctx.beginPath();
          ctx.moveTo(x, y);
          ctx.lineTo(tx, ty);
          ctx.stroke();
          ctx.beginPath();
          ctx.moveTo(tx - 6, ty);
          ctx.lineTo(tx + 6, ty);
          ctx.moveTo(tx, ty - 6);
          ctx.lineTo(tx, ty + 6);
          ctx.stroke();
          addLabel("truth", state.touring ? "True position" : "✛ TRUTH", tx, ty, 17, -19, "selected", 3, truthColor);
        }

        if (isSelected) {
          addLabel("focus", state.touring ? "Tracker's estimate" : `${clean(nameOf(t.id))}${height(t.mean[4])}`,
            x, y, 9, state.touring ? -45 : -11, "selected", 4);
        } else if (showLabels) {
          addLabel("t:" + t.id, clean(nameOf(t.id)), x, y, 6, -6);
        }
      }

      // Detections: a diamond where a tracker used the detection, an X where it did not, and a line to that track.
      const marks = state.showDetections ? detectionMarks(frame, Number(state.ukf && !!frame?.pair)) : [];
      noteDrawn(marks);
      {
        const usedColor = state.cvdPalette ? (light ? "#007a5a" : "#009e73") : (light ? "#18794e" : "#73f2a0");
        const unusedColor = state.cvdPalette ? (light ? "#a8420c" : "#d55e00") : (light ? "#b3430d" : "#ff8c59");
        ctx.lineWidth = 1.5;
        for (const m of marks) {
          const dx = toX(m.east), dy = toY(m.north);
          if (dx < -20 || dx > w + 20 || dy < -20 || dy > h + 20) continue;
          ctx.strokeStyle = m.link ? usedColor : unusedColor;
          ctx.beginPath();
          if (m.link) {
            ctx.moveTo(dx, dy - 5);
            ctx.lineTo(dx + 5, dy);
            ctx.lineTo(dx, dy + 5);
            ctx.lineTo(dx - 5, dy);
            ctx.closePath();
            ctx.moveTo(dx, dy);
            ctx.lineTo(toX(m.link.east), toY(m.link.north));
          } else {
            ctx.moveTo(dx - 4, dy - 4);
            ctx.lineTo(dx + 4, dy + 4);
            ctx.moveTo(dx - 4, dy + 4);
            ctx.lineTo(dx + 4, dy - 4);
          }
          ctx.stroke();
        }
      }

      // Avoid unused warning if demo mode disables follow on reset.
      void isDemo;
      void follow;

      ctx.restore();
      const tagsEl = el("tags");
      const markup = labelSpecs.length
        ? renderLabelTags(placer.place(labelSpecs, w, h, createDomLabelMetrics(tagsEl)))
        : (placer.reset(), "");
      if (markup !== lastTags) tagsEl.innerHTML = lastTags = markup;
      dirty = false;
      lastFrame = frame;
      lastCursor = history.cursor;
      lastSelected = state.selected;
      lastRange = cam.range;
      lastTx = cam.target[0];
      lastTy = cam.target[1];
      lastTz = cam.target[2];
      lastSx = cam.shift[0];
      lastSy = cam.shift[1];
      lastW = w;
      lastH = h;
      lastDpr = dpr;
      lastTruth = state.showTruth;
      lastDetections = state.showDetections;
      lastTrails = state.trails;
      lastFollow = state.following;
      lastCvd = state.cvdPalette;
      lastTouring = state.touring;
      lastLabelChoice = state.labelChoice;
      lastLight = light;
      lastMeta = meta;
    },
  };
}
