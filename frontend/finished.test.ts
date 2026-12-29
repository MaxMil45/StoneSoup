import { describe, expect, it } from "vitest";
import { type ControllerHooks, ViewerController } from "./controller.ts";
import { decode } from "./frame.ts";
import { HistoryBuffer, runOver } from "./history.ts";
import { state as templateState } from "./state.ts";
import { buffer, ss01 } from "./testing.ts";

const frame = (seq: number) => decode(buffer(ss01(seq, seq * 0.05, [{ id: 1 }])));

function viewer() {
  const history = new HistoryBuffer();
  const state = { ...templateState, connected: true, metadataPending: false, liveMetadata: {} as Record<string, unknown> };
  const text: Record<string, string> = {};
  const hooks: ControllerHooks = {
    history, state, connect() {}, inspect() {}, fit() {}, reset() {}, showFailure(reason) { throw Error(reason); },
    playback: (on) => { history.playing = on; },
    isDemo: () => false, baseScale: () => 1, nameOf: String,
    setText: (id, value) => { text[id] = value; },
    setDisabled() {}, schedule() {}, now: () => 0, setTimeout: () => 1, clearTimeout() {},
  };
  return { history, state, text, controller: new ViewerController({ render() {} }, hooks) };
}

describe("a finished live run", () => {
  it("is over only when its last scan is here", () => {
    const live = [frame(0), frame(1)];
    expect(runOver([], { status: "finished", tick: 1 })).toBe(false);
    expect(runOver(live, {})).toBe(false);
    expect(runOver(live, { status: "finished", tick: 2 })).toBe(false);
    expect(runOver(live, { status: "finished", tick: 1 })).toBe(true);
    expect(runOver(live, { status: "finished" })).toBe(true);
  });

  it("stops at its last scan and says so, also when the scans arrive after the metadata", () => {
    const { history, state, text, controller } = viewer();
    state.liveMetadata = { status: "finished", tick: 2 };
    history.push(frame(0));
    controller.tick(0);
    expect(text.status).toBe("\u25cf LIVE");
    history.push(frame(1));
    history.push(frame(2));
    controller.tick(1);
    controller.tick(2);
    expect(history.playing).toBe(false);
    expect(history.cursor).toBe(2);
    expect(text.status).toBe("FINISHED");
  });

  it("plays again from the start and stops again", () => {
    const { history, state, text, controller } = viewer();
    [0, 1, 2].forEach((seq) => history.push(frame(seq)));
    state.liveMetadata = { status: "finished", tick: 2 };
    controller.tick(0);
    history.seek(0);
    history.playing = true;
    controller.tick(10);
    expect(text.status).toBe("REPLAY");
    controller.tick(500);
    controller.tick(501);
    expect(history.cursor).toBe(2);
    expect(history.playing).toBe(false);
  });

  it("does not stop a run that goes on", () => {
    const { history, text, controller } = viewer();
    history.push(frame(0));
    controller.tick(0);
    history.push(frame(1));
    controller.tick(1);
    expect(history.playing).toBe(true);
    expect(text.status).toBe("\u25cf LIVE");
  });
});
