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
export function createDomLabelMetrics(tagsEl: HTMLElement): LabelMetrics {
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
  return {
    width: (text, cls) => {
      const s = styles.get(cls)!;
      ctx.font = s.font;
      return Math.ceil(ctx.measureText(text).width) + s.padX;
    },
    height: (cls) => styles.get(cls)!.h,
  };
}
