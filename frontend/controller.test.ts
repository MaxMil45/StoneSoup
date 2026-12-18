import { describe, expect, it } from "vitest";
import { type ControllerHooks, ViewerController, type ViewerRenderer } from "./controller.ts";
import { decode } from "./frame.ts";
import { type Frame, HistoryBuffer } from "./history.ts";
import { state as templateState } from "./state.ts";
import { buffer, ss01, type Row } from "./testing.ts";

const makeFrame = (seq: number, rows: Row[]) => decode(buffer(ss01(seq, seq * 0.05, rows)));

function makeHarness(overrides: Partial<ViewerRenderer> = {}) {
  const history = new HistoryBuffer();
  const state = {
    ...templateState,
    peaks: [] as number[],
    liveMetadata: {},
    fileMetadata: {},
  };
  const text: Record<string, string> = {};
  const html: Record<string, string> = {};
  const disabled: Record<string, boolean> = {};
  const inspected: Frame[] = [];
  const rendered: { frame: Frame | undefined; now: number; forceScene: boolean }[] = [];
  const failures: string[] = [];
  let connected = 0;
  let fitted = 0;
  let scheduled: ((now: number) => void) | undefined;
  let clock = 100;
  let playingCalls = 0;

  const renderer: ViewerRenderer = {
    render(frame, now, forceScene) {
      rendered.push({ frame, now, forceScene });
    },
    ...overrides,
  };

  const hooks: ControllerHooks = {
    history,
    state,
    connect: () => {
      connected++;
    },
    inspect: (frame) => {
      inspected.push(frame);
    },
    playback: (on) => {
      playingCalls++;
      history.playing = on;
    },
    fit: () => {
      fitted++;
    },
    reset: () => {},
    isDemo: () => false,
    baseScale: () => 1,
    nameOf: (id) => `T-0${id}`,
    setText: (id, value) => {
      text[id] = value;
    },
    setHtml: (id, value) => {
      html[id] = value;
    },
    setDisabled: (id, value) => {
      disabled[id] = value;
    },
    showFailure: (reason) => {
      failures.push(reason);
    },
    schedule: (cb) => {
      scheduled = cb;
    },
    now: () => clock,
    setTimeout: (fn) => {
      // Return a dummy handle without firing immediately.
      void fn;
      return 1;
    },
    clearTimeout: () => {},
  };

  const controller = new ViewerController(renderer, hooks);
  return {
    controller,
    history,
    state,
    text,
    html,
    disabled,
    inspected,
    rendered,
    failures,
    get connected() {
      return connected;
    },
    get fitted() {
      return fitted;
    },
    get playingCalls() {
      return playingCalls;
    },
    step(dtMs: number) {
      clock += dtMs;
      const cb = scheduled;
      scheduled = undefined;
      cb?.(clock);
    },
  };
}

describe("ViewerController with a stub renderer", () => {
  it("starts the connection, advances playback time, refreshes inspector, and delegates drawing", () => {
    const h = makeHarness();
    h.state.recorded = true;
    h.history.frames = [
      makeFrame(0, [{ id: 1, flags: 0 }]),
      makeFrame(1, [{ id: 1, flags: 1, avg: 8 }]),
      makeFrame(2, [{ id: 1, flags: 0 }]),
    ];
    h.history.cursor = 0;
    h.history.playing = true;

    h.controller.start();
    expect(h.connected).toBe(1);

    // First tick at +16 ms: stays at frame 0, fits once, inspects frame 0, renders with forceScene=true.
    h.step(16);
    expect(h.history.cursor).toBe(0);
    expect(h.fitted).toBe(1);
    expect(h.text.status).toBe("FILE ▶");
    expect(h.inspected.map((f) => f.seq)).toEqual([0]);
    expect(h.rendered[0].forceScene).toBe(true);
    expect(h.html.events).toContain("left:50%");
    expect(h.disabled.previous).toBe(true);
    expect(h.disabled.next).toBe(false);

    // Second tick at +16 ms (total 32 ms < 50 ms): idle redraw on frame 0 does not re-inspect.
    h.step(16);
    expect(h.history.cursor).toBe(0);
    expect(h.inspected).toHaveLength(1);
    expect(h.rendered[1].forceScene).toBe(false);

    // Third tick at +20 ms (total 52 ms >= 50 ms): advances to frame 1 and inspects it.
    h.step(20);
    expect(h.history.cursor).toBe(1);
    expect(h.inspected.map((f) => f.seq)).toEqual([0, 1]);
    expect(h.rendered[2].forceScene).toBe(true);

    // Fourth tick at +50 ms: reaches end of file buffer and pauses playback.
    h.step(50);
    expect(h.history.cursor).toBe(2);
    expect(h.history.playing).toBe(false);
    expect(h.playingCalls).toBe(1);
    expect(h.text.status).toBe("FILE Ⅱ");
    expect(h.disabled.previous).toBe(false);
    expect(h.disabled.next).toBe(true);
  });

  it("announces ended live tracks and re-inspects when revision changes", () => {
    const h = makeHarness();
    h.state.connected = true;
    h.state.metadataPending = false;
    h.history.push(makeFrame(0, [{ id: 1 }, { id: 2 }]));
    h.controller.start();
    h.step(16);
    expect(h.text.status).toBe("● LIVE");
    expect(h.disabled.live).toBe(false);

    // Track 1 disappears on the next live frame: notifies ended and selects track 2.
    h.history.push(makeFrame(1, [{ id: 2 }]));
    h.step(50);
    expect(h.text.ended).toBe("T-01 ended");
    expect(h.state.selected).toBe(2);

    // Incrementing revision forces a fresh inspect on the same frame.
    h.state.revision++;
    h.step(16);
    expect(h.inspected).toHaveLength(3);
  });

  it("stops scheduling when the renderer reports lost and reports render exceptions", () => {
    let isLost = false;
    let shouldThrow = true;
    const h = makeHarness({
      get lost() {
        return isLost;
      },
      render() {
        if (shouldThrow) throw Error("stub boom");
      },
    });
    h.controller.start();
    h.step(16);
    expect(h.failures[0]).toContain("stub boom");

    shouldThrow = false;
    isLost = true;
    h.step(16);
    expect(h.failures).toHaveLength(1);
  });
});
