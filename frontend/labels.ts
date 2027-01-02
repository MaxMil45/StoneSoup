export type LabelKind = "" | "track" | "selected" | "real";

export interface LabelSpec {
  key: string;
  text: string;
  x: number;
  y: number;
  ox?: number;
  oy?: number;
  cls?: LabelKind;
  color?: string;
  priority?: number; // 0 = secondary (dropped when crowded), >= 1 = primary
}

export interface PlacedLabel {
  key: string;
  text: string;
  left: number;
  top: number;
  width: number;
  height: number;
  cls: LabelKind;
  color?: string;
}

export interface LabelMetrics {
  width: (text: string, cls: LabelKind) => number;
  height: (cls: LabelKind) => number;
}

const PAD = 4, GAP = 2, CLOSE = 10;

const defaultMetrics: LabelMetrics = {
  width: (t, c) => Math.ceil(t.length * (c === "track" ? 7 : c === "real" ? 8 : 7.6)) + (c === "selected" ? 18 : 2),
  height: (c) => (c === "track" ? 15 : c === "selected" ? 20 : 16),
};

// The first point of a line that is in the picture, or undefined when none of it is. `project` gives
// [X, Y, Z] with the screen position at X / Z, Y / Z, so parts behind the camera (Z <= 0) are cut too.
export function firstInView(line: number[][], project: (p: number[]) => number[], vw: number, vh: number): number[] | undefined {
  const edges = (p: number[]) => {
    const [x, y, z] = project(p);
    return [z - 1e-6, x, vw * z - x, y, vh * z - y];
  };
  let a = edges(line[0]);
  if (a.every((d) => d >= 0)) return line[0];
  for (let i = 1; i < line.length; i++) {
    const b = edges(line[i]);
    let from = 0, to = 1;
    for (let k = 0; k < a.length; k++) {
      if (a[k] < 0 && b[k] < 0) to = -1;
      else if (a[k] < 0) from = Math.max(from, a[k] / (a[k] - b[k]));
      else if (b[k] < 0) to = Math.min(to, a[k] / (a[k] - b[k]));
    }
    if (from <= to) return line[i - 1].map((v, k) => v + from * (line[i][k] - v));
    a = b;
  }
  return undefined;
}

// Primary labels (priority >= 1) stay separated and inside the picture even when anchors coincide.
// Secondary labels (priority 0) stay close to their anchor and are dropped when no nearby slot is free.
export function createLabelPlacer() {
  let prevSlots = new Map<string, number>();
  return {
    reset() {
      prevSlots.clear();
    },
    place(specs: LabelSpec[], vw: number, vh: number, metrics: LabelMetrics = defaultMetrics): PlacedLabel[] {
      if (vw <= 2 * PAD || vh <= 2 * PAD || !specs.length) {
        prevSlots = new Map();
        return [];
      }
      const placed: PlacedLabel[] = [];
      const nextSlots = new Map<string, number>();
      const ordered = specs
        .map((s, i) => ({ s, i, p: s.priority ?? 0 }))
        .sort((a, b) => b.p - a.p || a.i - b.i);

      const free = (x: number, y: number, w: number, h: number) =>
        placed.every((q) => x + w + GAP <= q.left || q.left + q.width + GAP <= x || y + h + GAP <= q.top || q.top + q.height + GAP <= y);

      for (const { s, p: pri } of ordered) {
        const { x, y, text } = s;
        if (!text || !Number.isFinite(x) || !Number.isFinite(y)) continue;
        // Never pin a label to the edge for something that is out of view.
        if (x < -20 || x > vw + 20 || y < -20 || y > vh + 20) continue;

        const cls = s.cls ?? "";
        const lw = Math.min(Math.ceil(metrics.width(text, cls)), Math.floor(vw - 2 * PAD));
        const lh = Math.min(Math.ceil(metrics.height(cls)), Math.floor(vh - 2 * PAD));
        if (lw <= 0 || lh <= 0) continue;

        const clamp = (v: number, max: number) => Math.max(PAD, Math.min(max, Math.round(v)));
        const maxX = Math.max(PAD, Math.floor(vw - PAD - lw));
        const maxY = Math.max(PAD, Math.floor(vh - PAD - lh));
        const ox = s.ox ?? 8, oy = s.oy ?? -8;
        const px = x + ox, py = y + oy;
        const slots: [number, number][] = [
          [px, py], [x - lw - 10, py], [px, y - lh - 10], [px, y + 10],
          [x + 10, y - lh - 14], [x - lw - 10, y - lh - 14], [x + 10, y + 14], [x - lw - 10, y + 14],
          [x - lw / 2, y - lh - 14], [x - lw / 2, y + 14],
          [x - lw / 2, y - lh - 34], [x - lw / 2, y + 34], [x - lw - 24, y - lh / 2], [x + 24, y - lh / 2],
        ];
        const limit = pri > 0 ? slots.length : CLOSE;
        const prev = prevSlots.get(s.key);
        const order: number[] = [];
        // Keep the previous close slot while it stays free so labels do not jump frame to frame.
        if (prev !== undefined && prev < CLOSE && prev < limit) order.push(prev);
        for (let i = 0; i < limit; i++) if (i !== prev) order.push(i);

        let chosen: [number, number] | undefined, slot = -1;
        for (const i of order) {
          const lx = clamp(slots[i][0], maxX), ly = clamp(slots[i][1], maxY);
          if (free(lx, ly, lw, lh)) {
            chosen = [lx, ly];
            slot = i;
            break;
          }
        }
        // When every slot around a primary anchor is blocked, stack just above or below a blocker.
        if (!chosen && pri > 0) {
          const tx = clamp(px, maxX), ty = clamp(py, maxY);
          let best = Infinity;
          const tryAt = (lx: number, ly: number) => {
            const cx = clamp(lx, maxX), cy = clamp(ly, maxY);
            const d = Math.hypot(cx - tx, cy - ty);
            if (d < best && free(cx, cy, lw, lh)) {
              best = d;
              chosen = [cx, cy];
            }
          };
          for (const q of placed) {
            tryAt(tx, q.top - lh - GAP);
            tryAt(tx, q.top + q.height + GAP);
            tryAt(q.left, q.top - lh - GAP);
            tryAt(q.left, q.top + q.height + GAP);
          }
          for (let step = lh + GAP, k = 1; !chosen && k * step < vh; k++) {
            tryAt(tx, ty - k * step);
            tryAt(tx, ty + k * step);
          }
        }
        if (!chosen) continue;
        if (slot >= 0) nextSlots.set(s.key, slot);
        placed.push({ key: s.key, text, left: chosen[0], top: chosen[1], width: lw, height: lh, cls, color: s.color });
      }
      prevSlots = nextSlots;
      return placed;
    },
  };
}

export function renderLabelTags(placed: PlacedLabel[]) {
  return placed
    .map(
      (p) =>
        `<span class="${p.cls}" style="left:${p.left}px;top:${p.top}px${p.color ? `;color:${p.color}` : ""}">${p.text.replaceAll("&", "&amp;").replaceAll("<", "&lt;")}</span>`,
    )
    .join("");
}

// Measure with the computed CSS font and padding inside #tags so 150% text scaling fits accurately.
// Styles and measured string widths are cached per #tags element to avoid creating a canvas and
// forcing synchronous style recalculation on every rendered frame.
const MAX_WIDTH_CACHE = 2048;
type CachedMetrics = {
  dpr: number;
  width: number;
  height: number;
  metrics: LabelMetrics;
};
const metricsCache = new WeakMap<HTMLElement, CachedMetrics>();

export function createDomLabelMetrics(tagsEl: HTMLElement): LabelMetrics {
  const dpr = typeof devicePixelRatio === "number" ? devicePixelRatio : 1;
  const cw = tagsEl.clientWidth;
  const ch = tagsEl.clientHeight;
  const cached = metricsCache.get(tagsEl);
  if (cached && cached.dpr === dpr && cached.width === cw && cached.height === ch) {
    return cached.metrics;
  }
  const ctx = document.createElement("canvas").getContext("2d");
  if (!ctx) return defaultMetrics;
  const styles = new Map<LabelKind, { font: string; padX: number; h: number }>();
  const probe = document.createElement("span");
  probe.setAttribute("aria-hidden", "true");
  probe.style.cssText = "position:absolute;visibility:hidden;pointer-events:none;left:-9999px";
  tagsEl.appendChild(probe);
  try {
    for (const k of ["", "track", "selected", "real"] as LabelKind[]) {
      probe.className = k;
      const cs = getComputedStyle(probe);
      const sum = (...keys: string[]) => keys.reduce((n, key) => n + (parseFloat(cs.getPropertyValue(key)) || 0), 0);
      const font = `${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`;
      ctx.font = font;
      const m = ctx.measureText("Mg");
      const lh = parseFloat(cs.lineHeight);
      const h = Math.ceil(Number.isFinite(lh) ? lh : Math.max((parseFloat(cs.fontSize) || 12) * 1.25, (m.fontBoundingBoxAscent ?? 0) + (m.fontBoundingBoxDescent ?? 0)));
      styles.set(k, {
        font,
        padX: Math.ceil(sum("padding-left", "padding-right", "border-left-width", "border-right-width")) + 1,
        h: h + Math.ceil(sum("padding-top", "padding-bottom", "border-top-width", "border-bottom-width")),
      });
    }
  } finally {
    probe.remove();
  }
  const widthCache = new Map<string, number>();
  let activeFont = "";
  const metrics: LabelMetrics = {
    width: (text, cls) => {
      const key = cls + "\0" + text;
      const hit = widthCache.get(key);
      if (hit !== undefined) return hit;
      const s = styles.get(cls)!;
      if (activeFont !== s.font) {
        ctx.font = s.font;
        activeFont = s.font;
      }
      const value = Math.ceil(ctx.measureText(text).width) + s.padX;
      if (widthCache.size >= MAX_WIDTH_CACHE) widthCache.clear();
      widthCache.set(key, value);
      return value;
    },
    height: (cls) => styles.get(cls)!.h,
  };
  metricsCache.set(tagsEl, { dpr, width: cw, height: ch, metrics });
  return metrics;
}
