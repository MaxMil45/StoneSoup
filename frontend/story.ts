// Optional scenario story from producer metadata: a title, a question and captions pinned to times.
// Invalid entries are dropped, never thrown. Must match `normalize_story` in
// codec/stonesoup_webgpu_codec/__init__.py.
import { clean } from "./text.ts";

export type Caption = { time: number; text: string; tracker?: "a" | "b"; track?: number };
export type Story = { title: string; question: string; captions: Caption[] };

export const MAX_TITLE = 80;
export const MAX_QUESTION = 200;
export const MAX_CAPTIONS = 16;
export const MAX_CAPTION = 280;
const MAX_TRACK = 0xffffffff;

const record = (value: unknown): value is Record<string, unknown> =>
  !!value && typeof value === "object" && !Array.isArray(value);

// The cleaned text when it is a string of 1 to `max` characters (0 allowed when `empty`), otherwise undefined.
function text(value: unknown, max: number, empty = false) {
  if (typeof value !== "string") return;
  const out = clean(value, Infinity);
  return Array.from(out).length <= max && (empty || out) ? out : undefined;
}

function caption(raw: unknown, after: number): Caption | undefined {
  if (!record(raw)) return;
  const { time, tracker, track } = raw;
  const words = text(raw.text, MAX_CAPTION);
  if (typeof time !== "number" || !Number.isFinite(time) || time < 0 || time < after || !words) return;
  const out: Caption = { time, text: words };
  if (tracker !== undefined && tracker !== null) {
    if (tracker !== "a" && tracker !== "b") return;
    out.tracker = tracker;
  }
  if (track !== undefined && track !== null) {
    if (typeof track !== "number" || !Number.isInteger(track) || track < 0 || track > MAX_TRACK) return;
    out.track = track;
  }
  return out;
}

// Accepts metadata.story. Without a valid title there is no story. A bad question becomes empty, and a bad
// caption, one out of time order or one past the sixteenth is dropped.
export function parseStory(raw: unknown): Story | undefined {
  if (!record(raw)) return;
  const title = text(raw.title, MAX_TITLE);
  if (!title) return;
  const captions: Caption[] = [];
  if (Array.isArray(raw.captions))
    for (const item of raw.captions) {
      if (captions.length >= MAX_CAPTIONS) break;
      const next = caption(item, captions.at(-1)?.time ?? 0);
      if (next) captions.push(next);
    }
  return { title, question: text(raw.question, MAX_QUESTION, true) ?? "", captions };
}

// The first frame at or after `time`, or the last frame when the recording ends before it. Frame times
// rise within a recording, so a binary search finds it.
export function frameAt(frames: readonly { time: number }[], time: number) {
  let lo = 0, hi = frames.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (frames[mid].time < time) lo = mid + 1;
    else hi = mid;
  }
  return Math.max(0, Math.min(lo, frames.length - 1));
}

// Where each caption sits among `frames`. Marks, the current caption and previous/next all use these.
export function captionFrames(captions: readonly Caption[], frames: readonly { time: number }[]) {
  return captions.map((c) => frameAt(frames, c.time));
}

// The last caption at or before the cursor, or -1 before the first one. When several captions share that
// frame, the first one that `fits` wins (the viewer passes the selected tracker), else the last.
export function currentCaption(at: readonly number[], cursor: number, fits?: (index: number) => boolean) {
  let found = -1;
  at.forEach((frame, i) => {
    if (frame > cursor) return;
    if (found < 0 || at[found] !== frame || !fits?.(found)) found = i;
  });
  return found;
}

// Previous or next caption, or undefined when there is none that way. `now` is the caption on show. Stepping
// back from a frame past it returns to it, and captions that share a frame are visited one by one.
export function stepCaption(at: readonly number[], cursor: number, direction: -1 | 1, now = currentCaption(at, cursor)) {
  const index = direction > 0 ? now + 1 : at[now] < cursor ? now : now - 1;
  return index >= 0 && index < at.length ? index : undefined;
}
