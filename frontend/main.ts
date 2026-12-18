import { initCamera } from "./camera.ts";
import { showFailure } from "./dom.ts";
import { initInspector } from "./inspector.ts";
import { initPlayback } from "./playback.ts";
import { start } from "./renderer.ts";
import { initSession } from "./session.ts";

initCamera();
initInspector();
initPlayback();
initSession();
start().catch((e) => {
  showFailure(e.message);
  console.error(e);
});
