import { KEYBOARD_SHORTCUTS } from "./a11y.ts";
import { button, canvas, el, onCanvasChange } from "./dom.ts";
import { eigen } from "./frame.ts";
import type { Frame } from "./history.ts";
import { isDemo } from "./metadata.ts";
import { PointerTracker } from "./pointer.ts";
import { history, state } from "./state.ts";

// Orbit camera. The renderer reads it and writes right and up each frame.
export const cam = {
  yaw: 0,
  pitch: 0,
  range: 0,
  target: [0, 0, 0],
  right: [] as number[],
  up: [] as number[],
  baseScale: 1,
  // Moves the picture by this many CSS pixels right and up, like a shift lens, so nothing is stretched.
  shift: [0, 0],
  origin: [0, 0, 0],
};
// Screen positions (x, y, id) of the drawn tracks. The scene writes them and clicks read them.
export const picks = { points: new Float64Array(3 * 1024), size: 0 };

export function follow(on: boolean, closer = on) {
  state.following = on;
  button("follow").ariaPressed = String(on);
  if (closer) cam.range = 1550 * cam.baseScale;
}

export function fit(frame: Frame) {
  follow(false);
  const positions = frame.tracks.map(t => pos(t.mean));
  // Leave room for the volumes themselves, not only their centres.
  const sizes = frame.tracks.map(t => 2 * Math.sqrt(eigen(t.cov)[0]));
  if (state.showTruth && frame.truth)
    for (const row of frame.truth) if (row) positions.push(pos(row));
  if (!positions.length) return reset();
  cam.target = [0, 1, 2].map(i => {
    const axis = positions.map(p => p[i]);
    return (Math.min(...axis) + Math.max(...axis)) / 2;
  });
  // Keep the camera outside the largest covariance shell.
  const minimum = 1.5 * Math.max(0, ...sizes);
  // One track on its own also gets room for the way it goes in 1.5 seconds.
  const only = frame.tracks.length === 1 ? frame.tracks[0] : undefined;
  const radius = Math.max(2, only ? Math.max(minimum, 1.5 * Math.hypot(only.mean[1], only.mean[3], only.mean[5])) : 0, ...positions.map(p =>
    Math.hypot(...p.map((v, i) => v - cam.target[i]))));
  cam.range = radius * 2.8;
  const w = canvas.clientWidth;
  // Centre the tracks in the part of the picture above the story and caption cards.
  const covered = Math.min(el("narration").offsetHeight, 0.45 * canvas.clientHeight), h = canvas.clientHeight - covered;
  cam.shift = [0, covered / 2];
  if (w && h && !isDemo()) {
    // Solve perspective projection for distance, leaving 10% at each edge.
    const focal = Math.min(w, canvas.clientHeight) * 1.03;
    const { horizontal, vertical, forward } = cameraAxes();
    cam.range = Math.max(2.8 * minimum, 5.6, radius * 1.35);
    for (const [i, point] of positions.entries()) {
      const delta = point.map((x, j) => x - cam.target[j]);
      const size = Math.min(sizes[i] ?? 0, radius / 2);
      const span = Math.max((Math.abs(dot(delta, horizontal)) + size) / w,
        (Math.abs(dot(delta, vertical)) + size) / h);
      cam.range = Math.max(cam.range, focal * span / 0.4 - dot(delta, forward));
    }
  }
  cam.baseScale = cam.range / 6550;
  cam.origin = [cam.target[0], cam.target[1], 0];
}
export function cameraAxes() {
  const c = Math.cos(cam.yaw), s = Math.sin(cam.yaw), a = Math.cos(cam.pitch), b = Math.sin(cam.pitch);
  return { horizontal: [c, s, 0], vertical: [-s * b, c * b, a], forward: [-s * a, c * a, -b] };
}
export function reset() {
  follow(false);
  cam.shift = [0, 0];
  cam.yaw = 0.27;
  cam.pitch = 0.74;
  cam.baseScale = 1;
  cam.origin = [0, 0, 0];
  cam.range = 6550;
  cam.target = [0, 0, -420];
}
reset();
export const dot = (a: number[], b: number[]) =>
  a.reduce((s, v, i) => s + v * b[i], 0);
export const pos = (m: ArrayLike<number>) => [m[0], m[2], m[4]];

// Wire the camera buttons and canvas gestures.
export function initCamera() {
  button("truth").onclick = () => {
    state.showTruth = !state.showTruth;
    button("truth").ariaPressed = String(state.showTruth);
  };
  button("detections").onclick = () => {
    state.showDetections = !state.showDetections;
    button("detections").ariaPressed = String(state.showDetections);
  };
  button("follow").onclick = () => { state.autoFit = false; follow(!state.following); };
  button("trail").onclick = () => {
    state.trails = !state.trails;
    button("trail").ariaPressed = String(state.trails);
  };
  el("reset").onclick = () => { state.autoFit = false; reset(); };
  el("fit").onclick = () => {
    state.autoFit = false;
    const frame = history.frames[history.cursor];
    if (frame) fit(frame);
  };
  const paletteBtn = button("palette");
  paletteBtn.onclick = () => {
    state.cvdPalette = !state.cvdPalette;
    paletteBtn.ariaPressed = String(state.cvdPalette);
    if (state.cvdPalette) document.documentElement.dataset.palette = "cvd";
    else delete document.documentElement.dataset.palette;
    state.revision++;
  };
  const shortcuts = el("shortcuts");
  const list = el("shortcutsList");
  list.replaceChildren(
    ...KEYBOARD_SHORTCUTS.flatMap(([key, desc]) => {
      const dt = document.createElement("dt");
      dt.textContent = key;
      const dd = document.createElement("dd");
      dd.textContent = desc;
      return [dt, dd];
    }),
  );
  const toggleHelp = (open?: boolean) => {
    const show = open ?? shortcuts.hidden;
    shortcuts.hidden = !show;
    if (show) button("closeHelp").focus();
    else button("helpBtn").focus();
  };
  button("helpBtn").onclick = () => toggleHelp();
  button("closeHelp").onclick = () => toggleHelp(false);
  shortcuts.onclick = (e) => {
    if (e.target === shortcuts) toggleHelp(false);
  };
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !shortcuts.hidden) {
      e.preventDefault();
      toggleHelp(false);
      return;
    }
    if (
      e.ctrlKey ||
      e.metaKey ||
      e.altKey ||
      e.target instanceof HTMLSelectElement ||
      e.target instanceof HTMLInputElement ||
      e.target instanceof HTMLTextAreaElement
    )
      return;
    if (e.key === "?") {
      e.preventDefault();
      toggleHelp();
      return;
    }
    if (!shortcuts.hidden) return;
    const k = e.key.toLowerCase();
    if (k === "a" || k === "d") {
      e.preventDefault();
      state.autoFit = false;
      cam.yaw += (k === "a" ? 1 : -1) * 0.12;
    } else if (k === "w" || k === "s") {
      e.preventDefault();
      state.autoFit = false;
      cam.pitch = Math.max(0.06, Math.min(1.56, cam.pitch + (k === "w" ? -0.1 : 0.1)));
    } else if (k === "i" || k === "k" || k === "j" || k === "l") {
      e.preventDefault();
      state.autoFit = false;
      follow(false);
      const { horizontal, vertical } = cameraAxes();
      const step = cam.range * 0.08;
      const dx = k === "l" ? step : k === "j" ? -step : 0;
      const dy = k === "i" ? step : k === "k" ? -step : 0;
      cam.target = cam.target.map((v, idx) => v + dx * horizontal[idx] + dy * vertical[idx]);
    } else if (k === "q" || k === "+" || k === "=" || k === "e" || k === "-") {
      e.preventDefault();
      state.autoFit = false;
      const factor = k === "q" || k === "+" || k === "=" ? 0.85 : 1.18;
      cam.range = Math.min(18000 * cam.baseScale, Math.max(140 * cam.baseScale, cam.range * factor));
    } else if (k === "r") {
      e.preventDefault();
      state.autoFit = false;
      reset();
    } else if (k === "f") {
      e.preventDefault();
      state.autoFit = false;
      const frame = history.frames[history.cursor];
      if (frame) fit(frame);
    } else if (k === "t") {
      e.preventDefault();
      button("truth").click();
    }
  });
  function bindCanvas(target: HTMLCanvasElement) {
    const pointers = new PointerTracker();
    target.oncontextmenu = (e) => e.preventDefault();
    target.onpointerdown = (e) => {
      try {
        target.setPointerCapture(e.pointerId);
      } catch {
        // Synthetic pointer events in tests may not have an active browser pointer.
      }
      pointers.down(e.pointerId, e.clientX, e.clientY);
    };
    target.onpointermove = (e) => {
      const gesture = pointers.move(e.pointerId, e.clientX, e.clientY);
      if (gesture.kind === "none") return;
      if (gesture.kind === "drag") {
        const { dx, dy } = gesture;
        if (dx || dy) state.autoFit = false;
        if (e.shiftKey || (e.pointerType === "mouse" && e.buttons !== 1)) {
          follow(false);
          cam.target = cam.target.map(
            (v, i) =>
              v + ((dy * cam.up[i] - dx * cam.right[i]) * cam.range) / Math.max(1, target.clientHeight),
          );
        } else {
          cam.yaw -= dx * 0.006;
          cam.pitch = Math.max(0.06, Math.min(1.56, cam.pitch + dy * 0.006));
        }
      } else {
        // Two-finger pan + pinch zoom.
        state.autoFit = false;
        follow(false);
        cam.target = cam.target.map(
          (v, i) =>
            v + ((gesture.dy * cam.up[i] - gesture.dx * cam.right[i]) * cam.range) / Math.max(1, target.clientHeight),
        );
        cam.range = Math.min(
          18000 * cam.baseScale,
          Math.max(140 * cam.baseScale, cam.range * gesture.scale),
        );
      }
    };
    target.onpointerup = (e) => {
      const { tap } = pointers.up(e.pointerId);
      if (!tap) return;
      const rect = target.getBoundingClientRect();
      const ox = e.clientX - rect.left;
      const oy = e.clientY - rect.top;
      let best = 36;
      for (let i = 0; i < picks.size; i += 3) {
        const d = Math.hypot(ox - picks.points[i], oy - picks.points[i + 1]);
        if (d < best) {
          best = d;
          state.selected = picks.points[i + 2];
        }
      }
    };
    target.onpointercancel = (e) => pointers.cancel(e.pointerId);
    target.onlostpointercapture = (e) => pointers.cancel(e.pointerId);
    target.onwheel = (e) => {
      e.preventDefault();
      state.autoFit = false;
      cam.range = Math.min(18000 * cam.baseScale, Math.max(140 * cam.baseScale, cam.range * Math.exp(0.001 * e.deltaY)));
    };
  }
  bindCanvas(canvas);
  onCanvasChange(bindCanvas);
}
