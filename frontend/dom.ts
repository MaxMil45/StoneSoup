import { scaleBar } from "./overlays.ts";
import { state } from "./state.ts";

export const viewerMode = document.querySelector<HTMLMetaElement>('meta[name="viewer-mode"]')?.content;
export const el = (id: string) => document.getElementById(id)!;
export const button = (id: string) => el(id) as HTMLButtonElement;
export let canvas = document.querySelector("canvas")!;
export const pick = el("pick") as HTMLSelectElement;
export const slider = document.querySelector<HTMLInputElement>("input[type=range]")!;

// Keys that belong to a form field, a browser shortcut or an open dialog are not viewer shortcuts.
export const keyTaken = (e: KeyboardEvent) => e.ctrlKey || e.metaKey || e.altKey ||
  !!document.querySelector("dialog[open]") || !!(e.target as Element | null)?.closest?.("select, input, textarea");

// Per-browser conveniences. Storage can be blocked, and the viewer works the same without it.
// Embedded notebook/replay and kernel views stay isolated from shared storage (including on file://).
export function remember(key: string, value: string) {
  if (viewerMode === "widget" || viewerMode === "kernel") return;
  try { localStorage.setItem("stonesoup-" + key, value); } catch { /* blocked */ }
}
export function recall(key: string) {
  if (viewerMode === "widget" || viewerMode === "kernel") return null;
  try { return localStorage.getItem("stonesoup-" + key); } catch { return null; }
}

const canvasListeners: ((next: HTMLCanvasElement) => void)[] = [];

export function onCanvasChange(listener: (next: HTMLCanvasElement) => void) {
  canvasListeners.push(listener);
}

/**
 * Replace the active <canvas> element so a new rendering context (e.g. Canvas 2D after
 * WebGPU device loss) can be acquired on a clean element.
 */
export function replaceCanvas() {
  const fresh = document.createElement("canvas");
  canvas.replaceWith(fresh);
  canvas = fresh;
  for (const listener of canvasListeners) listener(fresh);
  return fresh;
}

export function showFailure(reason: string) {
  state.renderFailed = true;
  el("notice").textContent = reason + " · Reload to retry";
  el("notice").hidden = false;
}

// Distance scale bar in the legend, for the given screen scale at the camera target.
export function showScale(pxPerMetre: number) {
  const bar = scaleBar(pxPerMetre);
  el("scaleBar").style.width = (bar?.px ?? 0) + "px";
  el("scaleText").textContent = bar?.label ?? "";
}

// A tracker in the plane has no height to show.
export const height = (up: number) => Math.round(up) ? ` · ${Math.round(up)} m up` : "";
