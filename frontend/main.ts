import { cam, fit, follow, initCamera, reset } from "./camera.ts";
import { createCanvas2DRenderer } from "./canvas2d.ts";
import { connect, connectWhenAllowed, kernel } from "./connection.ts";
import { ViewerController, type ViewerRenderer } from "./controller.ts";
import { tourWanted } from "./deeplink.ts";
import { button, el, replaceCanvas, showFailure, viewerMode } from "./dom.ts";
import { initStory, showStory } from "./captions.ts";
import { initInspector, inspect } from "./inspector.ts";
import { isDemo, nameOf } from "./metadata.ts";
import { initPlayback, playback } from "./playback.ts";
import { createWebGPURenderer } from "./renderer.ts";
import { initSession } from "./session.ts";
import { state } from "./state.ts";
import { initTour, startTour } from "./tour.ts";

initCamera();
initInspector();
initPlayback();
initStory();
initSession();
initTour();
if (viewerMode === "kernel") kernel();
const touring = tourWanted(location.search, viewerMode, window.self !== window.top);
if (touring) void startTour();
// The 3D view is always dark, so what lies over it keeps the dark colours in a light theme.
const dark = (on: boolean) => document.querySelector("main")!.classList.toggle("dark", on);

function showFallbackBanner(badge: string, reason: string) {
  el("rendererBadge").textContent = badge;
  const info = el("fallbackInfo");
  info.textContent = reason;
  info.hidden = false;
}

async function boot() {
  const forced2d = new URLSearchParams(location.search).get("renderer") === "2d";
  const active: { controller?: ViewerController } = {};

  const switchToCanvas = (reason: string, badge = "2D FALLBACK") => {
    try {
      replaceCanvas();
      dark(false);
      const fallback = createCanvas2DRenderer();
      state.renderFailed = false;
      if (state.recorded || state.connected) el("notice").hidden = true;
      showFallbackBanner(badge, reason);
      active.controller?.setRenderer(fallback);
      return fallback;
    } catch (error) {
      showFailure(error instanceof Error ? error.message : String(error));
      throw error;
    }
  };

  let renderer: ViewerRenderer;
  if (forced2d) {
    dark(false);
    renderer = createCanvas2DRenderer();
    showFallbackBanner(
      "2D",
      "Top-down Canvas 2D mode (?renderer=2d) · Remove ?renderer=2d for 3D WebGPU in Chrome or Edge",
    );
  } else {
    try {
      renderer = await createWebGPURenderer((lostReason) => {
        switchToCanvas(
          `${lostReason} · Switched to top-down Canvas 2D fallback (WebGPU works in Chrome and Edge)`,
        );
      });
      el("rendererBadge").textContent = "WEBGPU";
    } catch (error) {
      const detail = error instanceof Error ? error.message : String(error);
      renderer = switchToCanvas(
        `${detail} · Showing top-down Canvas 2D fallback (3D WebGPU works in Chrome and Edge)`,
      );
    }
  }

  active.controller = new ViewerController(renderer, {
    connect: () => {
      if (viewerMode !== "kernel" && viewerMode !== "file" && viewerMode !== "widget" &&
          !new URLSearchParams(location.search).get("recording")) void (touring ? connectWhenAllowed() : connect());
    },
    inspect,
    playback,
    // The story card takes its place first, so the tracks are framed clear of it.
    fit: (frame) => {
      showStory();
      fit(frame);
      // A single live target would leave the picture at once.
      if (!state.recorded && frame.tracks.length === 1) follow(true, false);
    },
    reset,
    isDemo,
    baseScale: () => cam.baseScale,
    nameOf,
    setText: (id, value) => {
      el(id).textContent = value;
    },
    setHtml: (id, value) => {
      el(id).innerHTML = value;
    },
    setDisabled: (id, disabled) => {
      button(id).disabled = disabled;
    },
    showFailure,
    schedule: (cb) => requestAnimationFrame(cb),
    now: () => performance.now(),
    setTimeout: (fn, ms) => window.setTimeout(fn, ms),
    clearTimeout: (handle) => window.clearTimeout(handle),
  });
  active.controller.start();
}

boot().catch((e) => {
  showFailure(e instanceof Error ? e.message : String(e));
  console.error(e);
});
