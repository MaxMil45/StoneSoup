import { el } from "./dom.ts";
import { history, state } from "./state.ts";

export function showSource() {
  const credit = (state.recorded ? state.fileMetadata : state.liveMetadata).attribution;
  el("credit").textContent = typeof credit === "string" ? clean(credit, 96) : "";
  const { scenario, seed, mode } = state.recorded ? state.fileMetadata : state.liveMetadata;
  el("scenario").textContent = scenario === "linear" || scenario === "radar"
    ? (mode === "live" ? "LIVE \u00b7 " : "") + scenario.toUpperCase() + (Number.isInteger(seed) ? " · seed " + seed : "")
    : (typeof scenario === "string"
        ? scenario.replace(/[^a-z0-9 _.-]/gi, "").trim().slice(0, 32)
        : "") || "UNKNOWN SOURCE";
}
export function clean(value: string, length = 16) {
  return Array.from(value.replace(/[\p{C}\p{Zl}\p{Zp}]/gu, "").trim()).slice(0, length).join("");
}
export function mergeLabels(old: unknown, incoming: unknown) {
  const labels = new Map<string, string>();
  for (const source of [old, incoming]) {
    if (!source || typeof source !== "object" || Array.isArray(source)) continue;
    for (const [id, value] of Object.entries(source)) {
      if (!/^\d{1,10}$/.test(id) || typeof value !== "string") continue;
      const name = clean(value);
      if (name) {
        labels.delete(id);
        labels.set(id, name);
      }
    }
  }
  const encoder = new TextEncoder();
  let bytes = 0, count = 0;
  const result: Record<string, string> = {};
  for (const [id, name] of [...labels].reverse()) {
    bytes += encoder.encode(JSON.stringify(name)).length + id.length + 4;
    if (bytes > 30000 || count++ >= 2048) break;
    result[id] = name;
  }
  return result;
}
export function trackLabels() {
  const data = state.recorded ? state.fileMetadata : state.liveMetadata;
  return state.ukf && history.frames[history.cursor]?.pair ? data.compare_labels : data.labels;
}

export function nameOf(id: number) {
  const value = (trackLabels() as Record<string, unknown> | undefined)?.[id];
  return (typeof value === "string" && clean(value)) || "T-" + String(id).padStart(2, "0");
}

export function isDemo() {
  const { scenario } = state.recorded ? state.fileMetadata : state.liveMetadata;
  return scenario === "linear" || scenario === "radar";
}
