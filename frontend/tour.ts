import { claim, claimBars } from "./bars.ts";
import { cam, fit, pos } from "./camera.ts";
import { button, canvas, el, recall, viewerMode } from "./dom.ts";
import type { Frame } from "./history.ts";
import { goLive, playback, seek } from "./playback.ts";
import { cancelPendingLoad, openSample, sampleBundled } from "./session.ts";
import { history, state } from "./state.ts";
import { activeStory } from "./captions.ts";

// The guided opening: one target of the manoeuvre recording, seen by two trackers. Every number on the card is
// read from the frame on screen. The camera follows, and nothing about the data is scaled or moved.
const SAMPLE = "manoeuvre.ssr", TARGET = 1;
const START = 28.5, HOLD = 35; // seconds: straight flight, and 5 s into the turn

const metres = (v: number) => Math.round(v) + " m";
const still = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
const frameFrom = (time: number) => history.frames.findIndex((f) => f.time >= time);
const track = (frame: Frame | undefined) => {
  const i = frame?.tracks.findIndex((t) => t.id === state.selected) ?? -1;
  const truth = frame?.truth?.[i];
  return truth ? { row: frame!.tracks[i], truth } : undefined;
};

type Action = { label: string; run: () => void };
let step = 0, running = false, metadata: unknown, detections = true, truthShown = true;
let shown = "", turned = "", drift = 0;
// Eased camera: the point between the estimate and the truth relative to the estimate, and the distance.
let offset = [0, 0, 0], range = 70, written = "";

function card(title: string, text: string, actions: Action[]) {
  const box = el("tourActions"), focused = box.contains(document.activeElement);
  el("tourStep").textContent = step + " of 4";
  el("tourTitle").textContent = title;
  el("tourText").textContent = text;
  el("tourOwn").hidden = step !== 4;
  el("tourBars").hidden = step === 4;
  el("tour").classList.toggle("alarm", step === 2);
  button("tourSkip").hidden = step === 4;
  box.replaceChildren(...actions.map(({ label, run }) => {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = label;
    b.onclick = run;
    return b;
  }));
  if (focused) (box.firstElementChild as HTMLElement | null)?.focus();
}

function side(b: boolean) {
  if (state.ukf !== b) button(b ? "ukf" : "ekf").click();
  state.selected = TARGET;
  state.revision++;
}

function watch() {
  step = 1;
  side(false);
  seek(frameFrom(START));
  card("Is this tracker telling the truth?",
    "A tracker follows a target it only sees through noisy measurements. The glowing volume is where it says the target is. The violet cross is where the target really is.",
    [{ label: "Next", run: () => { seek(frameFrom(HOLD)); wrong(); } }]);
  running = !still();
  if (running) playback(true);
}

function wrong() {
  step = 2;
  side(false);
  const at = history.frames.findIndex((f, i) => i >= frameFrom(START) && f.tracks.some((t) => t.id === TARGET && t.flags & 1));
  const held = track(history.frames[frameFrom(HOLD)]), off = held && claim(held.row, held.truth);
  card(off ? `Sure to ${metres(off.claimed)}, wrong by ${metres(off.error)}` : "Confidently wrong",
    `${turned ? `The target started to turn at ${turned}. ` : ""}This tracker assumes straight lines, so it flies on, and its volume stays small: it has no idea it is wrong. ` +
    `The orange alert fired at ${history.frames[at]?.time.toFixed(1)} s from the measurements alone. It never saw the true position.`,
    [{ label: "Show me a tracker that copes", run: honest }, { label: "Replay", run: watch }]);
}

function honest() {
  step = 3;
  running = false;
  seek(frameFrom(HOLD));
  side(true);
  const now = track(history.frames[history.cursor]);
  const off = now && claim(now.row, now.truth);
  card("Same measurements, honest answer",
    "This tracker allows for turns, so it keeps a wider margin." +
    (off && off.error < off.claimed ? ` At the same moment the target is ${metres(off.error)} from its estimate, inside the ${metres(off.claimed)} it claims.` : "") +
    " A bigger volume is not a worse one if the target is really inside it.",
    [{ label: "Next", run: finish }, { label: "Back", run: () => { seek(frameFrom(HOLD)); wrong(); } }]);
}

function finish() {
  step = 4;
  card("Now check your own tracker",
    "A plot of positions shows where a tracker went. This shows whether to believe it, live, while it runs.",
    [
      { label: "Explore this recording", run: () => end() },
      ...(sampleBundled("approach.ssr") ? [{ label: "See real aircraft at Heathrow", run: () => { end(false); void openSample("approach.ssr"); } }] : []),
    ]);
}

// Leave the introduction. The recording stays open, at the same moment, with the whole scene in view.
function end(refit = true) {
  if (!state.touring) return;
  state.touring = false;
  running = false;
  state.showDetections = detections;
  state.showTruth = truthShown;
  button("truth").ariaPressed = String(truthShown);
  cam.shift = [0, 0];
  state.revision++;
  document.body.classList.remove("touring");
  el("tour").hidden = true;
  const frame = history.frames[history.cursor];
  if (refit && frame) {
    fit(frame);
    button("pause").focus();
  }
}

function follow(now: ReturnType<typeof track>, dt: number) {
  if (!now) return;
  if (running) drift += dt; // The view turns while the target moves, and holds still to be read.
  const key = [cam.yaw, cam.pitch, cam.range].join();
  if (written && key !== written) return; // The visitor took the camera. The next step takes it back.
  const estimate = pos(now.row.mean), truth = pos(now.truth), { error, claimed } = claim(now.row, now.truth);
  const ease = still() || !written ? 1 : 1 - Math.exp(-dt / 350);
  offset = offset.map((v, i) => v + ease * ((truth[i] - estimate[i]) / 2 - v));
  range += ease * (Math.max(52, 38 + 1.5 * error, 3.6 * claimed) - range);
  const w = canvas.clientWidth, h = canvas.clientHeight;
  // Keep the action clear of the card: up and to the right on a wide or short screen, up on a phone.
  const box = el("tour").getBoundingClientRect(), aside = w > h;
  cam.shift = aside ? [Math.min(box.width / 2, 0.24 * w), 0.05 * h] : [0, Math.min(0.5 * box.height, 0.28 * h)];
  cam.yaw = 0.2 + (still() ? 0 : 0.16 * Math.sin(drift / 9000));
  cam.pitch = 0.46;
  cam.range = range;
  cam.baseScale = range / 1550;
  cam.target = estimate.map((v, i) => v + offset[i]);
  written = [cam.yaw, cam.pitch, cam.range].join();
}

export async function startTour() {
  if (state.touring || !sampleBundled(SAMPLE)) return;
  state.touring = true;
  let ready = false;
  try {
    ready = await openSample(SAMPLE);
  } catch {
    // Offline or blocked: the plain viewer says what to do next.
  }
  // A live tracker, a dropped file, another sample or Cancel got there first.
  if (!state.touring) return;
  if (!ready) {
    state.touring = false;
    if (!state.recorded && !state.connected) {
      el("notice").textContent = "Pick a recording from Samples, drop an .ssr file here, or start a tracker";
      el("notice").hidden = false;
    }
    return;
  }
  metadata = state.fileMetadata;
  const story = activeStory();
  turned = story?.captions.length ? story.captions[0].time.toFixed(0) + " s" : "";
  detections = state.showDetections;
  state.showDetections = false;
  truthShown = state.showTruth;
  state.autoFit = false;
  state.following = false;
  if (recall("numbers") !== "open") (el("numbers") as HTMLDetailsElement).open = false;
  document.body.classList.add("touring");
  el("tour").hidden = false;
  written = "";
  range = 52;
  offset = [0, 0, 0];
  shown = "";
  drift = 0;
  watch();
  let last = performance.now();
  const loop = (time: number) => {
    if (!state.touring) return;
    if (!state.recorded || state.fileMetadata !== metadata) return end(false);
    const frame = history.frames[history.cursor], now = track(frame);
    state.autoFit = false;
    state.showTruth = true; // The words point at it.
    if (step < 4) state.selected = TARGET;
    const markup = now ? claimBars(now.row, now.truth) : "";
    if (markup !== shown) el("tourBars").innerHTML = shown = markup;
    if (running && now) {
      if (step === 1 && now.row.flags & 1) wrong();
      if (frame.time >= HOLD) {
        running = false;
        seek(frameFrom(HOLD));
      } else if (!history.playing) running = false; // Paused or scrubbed by the visitor.
    }
    follow(now, time - last);
    last = time;
    requestAnimationFrame(loop);
  };
  requestAnimationFrame(loop);
}

// A tracker on this computer answered while the introduction was loading or playing: show that instead.
export function yieldToLive() {
  if (!state.touring) return;
  cancelPendingLoad();
  end(false);
  state.touring = false;
  if (state.recorded) goLive();
}

export function initTour() {
  button("intro").hidden = !!viewerMode || !sampleBundled(SAMPLE);
  button("intro").onclick = () => void startTour();
  button("tourSkip").onclick = () => end();
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && state.touring && !e.defaultPrevented && !el("tour").hidden && !document.querySelector("dialog[open]") &&
        !document.querySelector(".def:popover-open")) end();
  });
}
