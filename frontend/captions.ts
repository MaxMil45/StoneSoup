import { button, el } from "./dom.ts";
import { seek } from "./playback.ts";
import { type Story, captionFrames, currentCaption, parseStory, stepCaption } from "./story.ts";
import { history, state } from "./state.ts";

// The parsed story is cached by the identity of the metadata value, so playback re-parses nothing and
// dismissing the card lasts until a different recording or session brings a new story.
let raw: unknown, story: Story | undefined, dismissed: unknown;

export function activeStory() {
  const next = (state.recorded ? state.fileMetadata : state.liveMetadata).story;
  if (next !== raw) {
    raw = next;
    story = parseStory(next);
  }
  return story;
}

// Frame indices of the active story's captions in the current review, for the lifecycle marks.
export function captionMarks() {
  const s = activeStory();
  return s ? captionFrames(s.captions, history.frames) : [];
}

function go(index: number | undefined) {
  const s = activeStory();
  if (!s || index === undefined || !history.frames.length) return;
  const { tracker, track } = s.captions[index];
  if (tracker && (history.frames[0].pair || history.frames[0].sigma) && state.ukf !== (tracker === "b"))
    button(tracker === "b" ? "ukf" : "ekf").click();
  if (track !== undefined) state.selected = track;
  seek(captionFrames([s.captions[index]], history.frames)[0]);
  state.revision++;
}

function step(direction: -1 | 1) {
  go(stepCaption(captionMarks(), history.cursor, direction));
}

// Called with every inspected frame. A recording without a story leaves everything hidden.
export function showStory() {
  const s = activeStory();
  const card = el("story"), bar = el("caption");
  card.hidden = !s || dismissed === raw;
  bar.hidden = !s?.captions.length;
  if (!s) return;
  if (el("storyTitle").textContent !== s.title) {
    el("storyTitle").textContent = s.title;
    el("storyQuestion").textContent = s.question;
    el("storyQuestion").hidden = !s.question;
  }
  if (bar.hidden) return;
  const at = captionMarks();
  const now = currentCaption(at, history.cursor);
  const words = now < 0
    ? s.captions.length + (s.captions.length === 1 ? " caption" : " captions") + ". Press next to start."
    : "Caption " + (now + 1) + " of " + s.captions.length + ": " + s.captions[now].text;
  if (el("captionText").textContent !== words) el("captionText").textContent = words;
  button("captionPrev").disabled = stepCaption(at, history.cursor, -1) === undefined;
  button("captionNext").disabled = stepCaption(at, history.cursor, 1) === undefined;
}

export function initStory() {
  button("storyClose").onclick = () => {
    dismissed = raw;
    el("story").hidden = true;
    (button("captionNext").disabled || el("caption").hidden ? button("pause") : button("captionNext")).focus();
  };
  button("captionPrev").onclick = () => step(-1);
  button("captionNext").onclick = () => step(1);
  document.addEventListener("keydown", (e) => {
    if (e.target instanceof HTMLSelectElement || e.target instanceof HTMLInputElement) return;
    if (e.ctrlKey || e.metaKey || e.altKey || (e.key !== "[" && e.key !== "]")) return;
    e.preventDefault();
    step(e.key === "[" ? -1 : 1);
  });
}
