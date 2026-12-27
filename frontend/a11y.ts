export type PlotMode = "ANIS" | "NEES" | "Error" | "GOSPA";

// One line under the plot that says how to read it.
export const PLOT_HELP: Record<PlotMode, string> = {
  ANIS: "Average measurement surprise. Above the dashed limit the filter is overconfident.",
  NEES: "Real error, squared, against the filter's own uncertainty. A consistent filter stays in the shaded band.",
  Error: "Distance from the estimate to the truth. It says nothing about whether the filter admits it.",
  GOSPA: "One score for the whole scene: distance plus missed and false tracks. Lower is better.",
};

export interface PlotSummaryInput {
  mode: PlotMode;
  values: number[];
  limits?: number[];
  band?: number[];
  spanSeconds: number;
  lostFrames?: number;
}

/**
 * Plain-text summary of the active plot for screen readers and keyboard users.
 */
export function summarizePlot({
  mode,
  values,
  limits = [],
  band: [lo, hi] = [NaN, NaN],
  spanSeconds,
  lostFrames = 0,
}: PlotSummaryInput): string {
  const finite = values
    .map((v, i) => ({ v, i }))
    .filter(({ v }) => Number.isFinite(v));
  const gap = lostFrames > 0 ? ` ${lostFrames} lost ${lostFrames === 1 ? "frame" : "frames"} before cursor.` : "";
  if (!finite.length) {
    return `${mode}: no finite samples in the last ${spanSeconds} s.${gap}`;
  }
  const latest = finite[finite.length - 1];
  let peak = finite[0];
  for (const item of finite) if (item.v > peak.v) peak = item;
  const countText = `${finite.length} ${finite.length === 1 ? "sample" : "samples"} over ${spanSeconds} s`;

  if (mode === "ANIS") {
    const bound = limits[latest.i];
    const above = Number.isFinite(bound) && latest.v > bound;
    const boundText = Number.isFinite(bound)
      ? ` against ${bound.toFixed(2)} bound (${above ? "above bound — alert" : "within bound"})`
      : "";
    return `ANIS: latest ${latest.v.toFixed(2)}${boundText}; peak ${peak.v.toFixed(2)} across ${countText}.${gap}`;
  }
  if (mode === "NEES") {
    const state =
      latest.v < lo ? " (below" : latest.v > hi ? " (above" : " (inside";
    const range = Number.isFinite(hi) ? `${state} 95% band ${lo.toFixed(2)}–${hi.toFixed(2)})` : "";
    return `NEES: latest ${latest.v.toFixed(2)}${range}; peak ${peak.v.toFixed(2)} across ${countText}.${gap}`;
  }
  if (mode === "Error") {
    return `3D position error: latest ${latest.v.toFixed(1)} m; peak ${peak.v.toFixed(1)} m across ${countText}.${gap}`;
  }
  return `GOSPA: latest ${latest.v.toFixed(1)} m; peak ${peak.v.toFixed(1)} m across ${countText}.${gap}`;
}

export const KEYBOARD_SHORTCUTS: [string, string][] = [
  ["Space", "Play or pause replay"],
  ["← / →", "Step one frame backward or forward"],
  ["A / D", "Orbit camera left or right"],
  ["W / S", "Tilt camera pitch up or down"],
  ["I / J / K / L", "Pan camera target"],
  ["+ / - (or Q / E)", "Zoom in or out"],
  ["F", "Fit view to active tracks"],
  ["R", "Reset camera view"],
  ["T", "Toggle ground truth overlay"],
  ["[ / ]", "Previous or next story caption"],
  ["?", "Open or close this shortcuts list"],
  ["Esc", "Close this list or the details, or skip the introduction"],
];
