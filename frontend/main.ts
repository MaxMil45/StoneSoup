import { cam, fit, initCamera, reset } from "./camera.ts";
import { connect } from "./connection.ts";
import { ViewerController } from "./controller.ts";
import { button, el, showFailure } from "./dom.ts";
import { initInspector, inspect } from "./inspector.ts";
import { isDemo, nameOf } from "./metadata.ts";
import { initPlayback, playback } from "./playback.ts";
import { createWebGPURenderer } from "./renderer.ts";
import { initSession } from "./session.ts";

initCamera();
initInspector();
initPlayback();
initSession();
createWebGPURenderer()
  .then((renderer) =>
    new ViewerController(renderer, {
      connect,
      inspect,
      playback,
      fit,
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
    }).start(),
  )
  .catch((e) => {
    showFailure(e.message);
    console.error(e);
  });
