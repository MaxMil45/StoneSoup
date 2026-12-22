import { button, el, slider } from "./dom.ts";
import { showSource } from "./metadata.ts";
import { cancelPendingLoad } from "./session.ts";
import { history, state } from "./state.ts";

export function seek(index: number) {
  state.sceneSeek = undefined;
  history.seek(index);
  playback(false);
}

export function playback(on: boolean) {
  history.playing = on;
  el("pause").textContent = on ? "Ⅱ" : "▶";
  el("pause").ariaLabel = on ? "Pause" : "Replay";
}

// Leave a recording and show the live tracker, even before its first frame.
export function goLive() {
  cancelPendingLoad();
  if (state.recorded) state.autoFit = true;
  state.recorded = false;
  history.resumeLive();
  showSource();
  slider.max = String(Math.max(0, history.frames.length - 1));
  playback(true);
}

export function initPlayback() {
  button("previous").onclick = () =>
    seek(state.peaks.filter((p) => p < history.cursor).at(-1) ?? history.cursor);
  button("next").onclick = () =>
    seek(state.peaks.find((p) => p > history.cursor) ?? history.cursor);
  document.addEventListener("keydown", (e) => {
    if (
      e.target instanceof HTMLSelectElement ||
      e.target instanceof HTMLInputElement
    )
      return;
    if (e.code === "Space" && !(e.target instanceof HTMLButtonElement)) {
      e.preventDefault();
      playback(!history.playing);
    }
    if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
      e.preventDefault();
      seek(history.cursor + (e.key === "ArrowRight" ? 1 : -1));
    }
  });
  el("pause").onclick = () => playback(!history.playing);
  const speed = el("speed") as HTMLSelectElement;
  speed.onchange = () => {
    const value = Number(speed.value);
    if (Number.isFinite(value) && value > 0) state.speed = value;
  };
  slider.oninput = () => seek(+slider.value);
  el("live").onclick = goLive;
}
