import { el, slider, viewerMode } from "./dom.ts";
import { decode } from "./frame.ts";
import { type Frame } from "./history.ts";
import { mergeLabels, showSource } from "./metadata.ts";
import { LiveDecodeTracker } from "./recording.ts";
import { playback } from "./playback.ts";
import { history, state } from "./state.ts";
import { clean } from "./text.ts";
import { yieldToLive } from "./tour.ts";

const decodeTracker = new LiveDecodeTracker();
// The producer's run, the first frame since the connection opened and why the last connection ended.
let session: string | undefined, joined: Frame | undefined, ended = "";

export function connect() {
  let ws: WebSocket;
  try {
    const url = new URL(new URLSearchParams(location.search).get("producer")
      ?? (viewerMode ? "ws://" + location.host + (viewerMode === "compare" ? "/compare" : "/") : "ws://127.0.0.1:8765/compare"));
    if (!["ws:", "wss:"].includes(url.protocol)) throw Error();
    const last = history.live.at(-1);
    // Ask for the scans so far, or only the missing ones when coming back to the same run.
    url.searchParams.set("after", String(session && last ? last.seq : -1));
    if (session) url.searchParams.set("session", session);
    ws = new WebSocket(url);
  } catch {
    el("notice").textContent = "Invalid producer URL - Use ws:// or wss://";
    el("notice").hidden = false;
    return;
  }
  ws.onopen = () => {
    decodeTracker.reset();
    joined = undefined;
    ended = "";
    state.metadataPending = true;
    state.liveMetadata = {};
    showSource();
    yieldToLive();
    void refresh();
  };
  async function refresh() {
    if (ws.readyState !== WebSocket.OPEN) return;
    const url = new URL("/metadata", ws.url);
    url.protocol = url.protocol === "wss:" ? "https:" : "http:";
    try {
      const response = await fetch(url, { cache: "no-store", signal: AbortSignal.timeout(5000) });
      if (!response.ok) return;
      const data = await response.json();
      if (ws.readyState === WebSocket.OPEN && data && typeof data === "object" && !Array.isArray(data)) {
        for (const key of ["labels", "compare_labels"])
          if (data[key] || state.liveMetadata[key]) data[key] = mergeLabels(state.liveMetadata[key], data[key]);
        if (Number(data.format_version) > 2) {
          el("notice").textContent = "Newer format, update the viewer";
          el("notice").hidden = false;
          return;
        }
        if (typeof data.session_id === "string") {
          if (session && session !== data.session_id) {
            history.restart(joined);
            playback(history.playing); // A new run is followed again, also after one that was over.
            state.autoFit = true;
            slider.max = String(Math.max(0, history.frames.length - 1));
          }
          session = data.session_id;
        }
        state.liveMetadata = data;
        if (!state.recorded) state.revision++;
        if (data.status === "computing" && !state.connected && !state.recorded && !state.renderFailed)
          el("notice").textContent = "Computing tracks - waiting for the first frame";
        showSource();
      }
    } catch {
      // Custom producers may only provide the WebSocket stream.
    } finally {
      if (ws.readyState === WebSocket.OPEN) {
        state.metadataPending = false;
        setTimeout(refresh, 2000);
      }
    }
  };
  ws.binaryType = "arraybuffer";
  ws.onmessage = (e) => {
    acceptFrame(e.data);
  };
  ws.onclose = (event) => {
    state.connected = false;
    const reason = clean(event.reason, 120);
    if (reason === "finished") ended = "The run finished. Play it again, scrub back through it, or save the session";
    else if (reason === "stopped") ended = "The monitor was stopped. Scrub back through the run, or save the session";
    else if (reason.startsWith("failed: ")) ended = "The tracker stopped with an error: " + reason.slice(8);
    if (!state.renderFailed && !state.recorded && !state.touring) {
      el("notice").textContent = ended || "No tracker is running at " + new URL(ws.url).host +
        " yet, and this page keeps looking. Pick a recording from Samples, or drop an .ssr file here";
      el("notice").hidden = false;
    }
    setTimeout(connect, 1500);
  };
}

function acceptFrame(data: unknown) {
    let frame: Frame;
    try {
      if (!(data instanceof ArrayBuffer))
        throw Error("Expected binary frame");
      frame = decode(data, state.ukf);
    } catch (error) {
      const notice = decodeTracker.recordError(error);
      console.warn("Skipping invalid telemetry", error);
      if (!state.renderFailed && !state.recorded) {
        el("notice").textContent = notice;
        el("notice").hidden = false;
      }
      return;
    }
    decodeTracker.recordValid();
    state.connected = true;
    if (!state.renderFailed && !state.recorded) el("notice").hidden = true;
    joined ??= frame;
    history.push(frame);
    slider.max = String(history.frames.length - 1);
}

// Chrome and Edge ask before a public page may reach this computer. Nobody should meet that question before they
// know what the page is, so while it would be asked, connecting waits for the Connect tracker button.
export async function connectWhenAllowed() {
  if (!/^(localhost|127\.\d+\.\d+\.\d+|\[::1\])$/.test(location.hostname))
    for (const name of ["loopback-network", "local-network-access"])
      try {
        const { state: answer } = await navigator.permissions.query({ name: name as PermissionName });
        if (answer !== "prompt") break;
        const ask = el("connect") as HTMLButtonElement;
        ask.hidden = false;
        ask.onclick = () => {
          ask.hidden = true;
          if (!state.recorded) el("notice").textContent = "Connecting to 127.0.0.1:8765";
          connect();
        };
        return;
      } catch { /* This browser does not know the name, so it does not ask. */ }
  connect();
}

export function kernel() {
  window.addEventListener("message", event => {
    if (event.source !== window.parent || !event.data) return;
    const {metadata, data, ended} = event.data;
    if (ended) {
      state.connected = false;
      el("notice").textContent = ended;
      el("notice").hidden = false;
    } else if (metadata && data) {
      state.liveMetadata = metadata;
      state.metadataPending = false;
      showSource();
      acceptFrame(data);
    }
  });
}
