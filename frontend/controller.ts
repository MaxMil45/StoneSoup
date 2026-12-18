import { type Frame, type HistoryBuffer, review } from "./history.ts";
import { history as defaultHistory, state as defaultState } from "./state.ts";

export const DEFAULT_STEP_MS = 50;
export const MAX_GAP_STEP_MS = 60_000;

/**
 * Compute the wall-clock replay interval (ms at 1x) between two consecutive frames.
 * - Positive timestamp delta within 60 s: exact `(next.time - cur.time) * 1000`.
 * - Repeated timestamp (`delta <= 0`) or loop reset (`next.seq <= cur.seq`): fallback cadence.
 * - Large outage gap (`delta > 60 s`): clamped to 60 s so replay does not appear frozen.
 */
export function stepIntervalMs(cur: Frame, next: Frame, fallbackMs = DEFAULT_STEP_MS) {
  const delta = next.time - cur.time;
  if (next.seq <= cur.seq || !Number.isFinite(delta) || delta <= 0) return fallbackMs;
  return Math.min(MAX_GAP_STEP_MS, delta * 1000);
}

/**
 * Count lost frames immediately preceding `cursor` (sequence jump > 1 with monotonic time).
 * Distinct from missed detections, which keep contiguous sequence numbers and set coasting bit 1.
 */
export function lostFramesBefore(frames: Frame[], cursor: number) {
  if (cursor <= 0 || cursor >= frames.length) return 0;
  const cur = frames[cursor], prev = frames[cursor - 1];
  if (cur.seq <= prev.seq) return 0;
  return Math.max(0, cur.seq - prev.seq - 1);
}

export interface ViewerRenderer {
  readonly lost?: boolean;
  render(frame: Frame | undefined, now: number, forceScene: boolean): void;
}

export interface ControllerHooks {
  connect(): void;
  inspect(frame: Frame): void;
  playback(on: boolean): void;
  fit(frame: Frame): void;
  reset(): void;
  isDemo(): boolean;
  baseScale(): number;
  nameOf(id: number): string;
  setText(id: string, value: string): void;
  setHtml(id: string, value: string): void;
  setDisabled(id: string, disabled: boolean): void;
  showFailure(reason: string): void;
  schedule(callback: (now: number) => void): void;
  now(): number;
  setTimeout(callback: () => void, ms: number): number;
  clearTimeout(handle: number): void;
  history?: HistoryBuffer;
  state?: typeof defaultState;
}

/**
 * Renderer-independent viewer loop: starts the live connection, advances replay time,
 * updates HUD status/peaks/inspector, and hands frames to any ViewerRenderer.
 */
export class ViewerController {
  private renderer: ViewerRenderer;
  private readonly hooks: ControllerHooks;
  private readonly history: HistoryBuffer;
  private readonly state: typeof defaultState;
  private readonly samples: number[] = [];
  private readonly sorted: number[] = [];
  private lastEvents = "";
  private lastStatus = "";
  private lastPerf = "";
  private endTimer: number | undefined;
  private latest: Frame | undefined;
  private seen: number;
  private prev = 0;
  private acc = 0;
  private lastCursor = 0;
  private old: Frame | undefined;
  private oldId = 0;
  private running = false;
  private readonly drawBound: (now: number) => void;

  constructor(renderer: ViewerRenderer, hooks: ControllerHooks) {
    this.renderer = renderer;
    this.hooks = hooks;
    this.history = hooks.history ?? defaultHistory;
    this.state = hooks.state ?? defaultState;
    this.seen = this.state.revision;
    this.lastCursor = this.history.cursor;
    this.drawBound = (now) => this.draw(now);
  }

  private fallbackStepMs() {
    const meta = this.state.recorded ? this.state.fileMetadata : this.state.liveMetadata;
    const rate = typeof meta.rate_hz === "number" ? meta.rate_hz : NaN;
    return Number.isFinite(rate) && rate > 0 ? 1000 / rate : DEFAULT_STEP_MS;
  }

  start() {
    this.hooks.connect();
    this.prev = this.hooks.now();
    this.lastCursor = this.history.cursor;
    this.running = true;
    this.hooks.schedule(this.drawBound);
  }

  /**
   * Swap the active renderer (e.g. WebGPU -> Canvas 2D on device loss) while
   * keeping the live connection, history, cursor, selection and inspector intact.
   */
  setRenderer(renderer: ViewerRenderer) {
    this.renderer = renderer;
    this.state.revision++;
    if (!this.running) {
      this.running = true;
      this.prev = this.hooks.now();
      this.hooks.schedule(this.drawBound);
    }
  }

  draw(now: number) {
    if (this.renderer.lost) {
      this.running = false;
      return;
    }
    this.hooks.schedule(this.drawBound);
    try {
      this.tick(now);
    } catch (error) {
      this.hooks.showFailure("Rendering failed · " + String(error));
    }
  }

  tick(now: number) {
    const dt = now - this.prev;
    this.prev = now;
    this.samples.push(dt);
    if (this.samples.length > 120) this.samples.shift();

    const { frames, playing } = this.history;
    if (this.history.cursor !== this.lastCursor) this.acc = 0;
    if (playing && this.history.cursor < frames.length - 1) {
      const speed = Number.isFinite(this.state.speed) && this.state.speed > 0 ? this.state.speed : 1;
      const fallback = this.fallbackStepMs();
      this.acc += Math.max(0, dt) * speed;
      while (this.history.cursor < frames.length - 1) {
        const needed = stepIntervalMs(frames[this.history.cursor], frames[this.history.cursor + 1], fallback);
        // 1 µs tolerance absorbs binary32 header timestamp rounding (e.g. fround(0.05) * 1000 = 50.0000007 ms).
        if (this.acc + 1e-3 < needed) break;
        this.acc = Math.max(0, this.acc - needed);
        this.history.cursor++;
      }
      if (this.history.cursor === frames.length - 1) this.acc = 0;
    } else if (this.history.cursor >= frames.length - 1) {
      this.acc = 0;
    }
    this.lastCursor = this.history.cursor;

    const cursor = this.history.cursor;
    if (playing && frames !== this.history.live && cursor === frames.length - 1)
      this.hooks.playback(false);

    const status = this.state.recorded
      ? this.history.playing
        ? "FILE ▶"
        : "FILE Ⅱ"
      : !this.state.connected
        ? "OFFLINE"
        : !playing
          ? "PAUSED"
          : cursor < frames.length - 1
            ? "REPLAY"
            : "● LIVE";
    if (this.lastStatus !== status) {
      this.lastStatus = status;
      this.hooks.setText("status", status);
    }

    for (let i = 0; i < this.samples.length; i++) this.sorted[i] = this.samples[i];
    this.sorted.length = this.samples.length;
    this.sorted.sort((a, b) => a - b);
    const perf = this.sorted[Math.ceil(this.samples.length * 0.95) - 1].toFixed(1);
    if (this.lastPerf !== perf) {
      this.lastPerf = perf;
      this.hooks.setText("perf", perf);
    }

    let forceScene = false;
    const frame = frames[cursor];
    if (
      this.state.autoFit &&
      frame?.tracks.length &&
      (this.state.recorded || !this.state.metadataPending)
    ) {
      this.state.autoFit = false;
      if (!this.hooks.isDemo()) this.hooks.fit(frame);
      else if (this.hooks.baseScale() !== 1) this.hooks.reset();
      forceScene = true;
    }

    if (this.seen !== this.state.revision) {
      this.latest = this.old = undefined;
      this.seen = this.state.revision;
    }

    this.hooks.setDisabled("live", !this.history.live.length);

    if (frame && frame !== this.state.sceneSeek && !frame.tracks.some((t) => t.id === this.state.selected)) {
      if (
        !this.state.recorded &&
        this.history.atLive &&
        this.old?.tracks.some((t) => t.id === this.state.selected)
      ) {
        this.hooks.setText("ended", this.hooks.nameOf(this.state.selected) + " ended");
        if (this.endTimer !== undefined) this.hooks.clearTimeout(this.endTimer);
        this.endTimer = this.hooks.setTimeout(() => this.hooks.setText("ended", ""), 2500);
      }
      if (frame.tracks.length) this.state.selected = frame.tracks[0].id;
    }

    if (
      frame &&
      (this.latest !== frames.at(-1) ||
        this.oldId !== this.state.selected ||
        Boolean(this.old?.tracks.length) !== Boolean(frame.tracks.length))
    ) {
      this.latest = frames.at(-1);
      this.state.peaks = frame.tracks.length ? review(frames, this.state.selected).peaks : [];
      const events = this.state.peaks
        .map(
          (p) =>
            '<span style="left:' +
            (100 * p) / Math.max(1, frames.length - 1) +
            '%"></span>',
        )
        .join("");
      if (events !== this.lastEvents) {
        this.lastEvents = events;
        this.hooks.setHtml("events", events);
      }
    }

    this.hooks.setDisabled("previous", !this.state.peaks.some((i) => i < cursor));
    this.hooks.setDisabled("next", !this.state.peaks.some((i) => i > cursor));

    if (frame && (this.old !== frame || this.oldId !== this.state.selected)) {
      forceScene = true;
      this.hooks.inspect(frame);
      this.old = frame;
      this.oldId = this.state.selected;
    }

    this.renderer.render(frame, now, forceScene);
  }
}
