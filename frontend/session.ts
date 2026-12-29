import { button, el, slider, viewerMode } from "./dom.ts";
import { openSession, saveSession } from "./frame.ts";
import { showSource } from "./metadata.ts";
import { seek } from "./playback.ts";
import {
  decodeBase64,
  isAbortError,
  MAX_RECORDING_BYTES,
  readBoundedResponse,
  SessionLoadGuard,
} from "./recording.ts";
import { parseDeepLink, type DeepLink } from "./deeplink.ts";
import { filterSampleNames } from "./samples.ts";
import { history, state } from "./state.ts";

declare const __BUNDLED_SAMPLES__: string[] | undefined;

const loader = new SessionLoadGuard();

function hideLoadingNotice() {
  if (state.renderFailed) return;
  el("notice").hidden = true;
}

function showLoadingNotice(label: string) {
  if (state.renderFailed) return;
  const notice = el("notice");
  notice.replaceChildren(document.createTextNode(label + " "));
  const cancel = document.createElement("button");
  cancel.type = "button";
  cancel.textContent = "Cancel";
  cancel.onclick = () => {
    loader.cancel();
    hideLoadingNotice();
  };
  notice.append(cancel);
  notice.hidden = false;
}

export function cancelPendingLoad() {
  if (!loader.active) return;
  loader.cancel();
  hideLoadingNotice();
}

const bundled = typeof __BUNDLED_SAMPLES__ !== "undefined" ? __BUNDLED_SAMPLES__ : undefined;
export const sampleBundled = (name: string) => !bundled || bundled.includes(name);
// Open a bundled sample. Resolves to false when something else was opened first. Relative URL so the viewer works from any base path, e.g. GitHub Pages.
let load: (url: URL) => Promise<boolean>;
export const openSample = (name: string) => load(new URL("samples/" + name, location.href));

export function initSession() {
  button("save").onclick = () => {
    const link = document.createElement("a");
    try {
      link.href = URL.createObjectURL(saveSession(
        history.frames, state.recorded ? state.fileMetadata : state.liveMetadata, state.recorded ? "file" : "live",
      ));
    } catch (error) {
      return alert("Cannot save session. " + error);
    }
    link.download = "stonesoup.ssr";
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  };
  const file = el("file") as HTMLInputElement;
  button("open").onclick = el("startOpen").onclick = () => file.click();
  el("startSample").onclick = () => void openSample("radar.ssr").catch((e) => alert("Cannot load sample. " + e));
  el("start").hidden = !!viewerMode;
  el("startSample").hidden = !sampleBundled("radar.ssr");

  function commitSession(buf: ArrayBuffer, start: DeepLink = {}) {
    // Decode completely before mutating the active review, so failures keep the previous review intact.
    const session = openSession(buf, state.ukf);
    if (!session.frames.length) throw Error("This recording has no scans");
    history.frames = session.frames;
    state.fileMetadata = session.metadata;
    state.recorded = true;
    state.autoFit = true;
    showSource();
    slider.max = String(history.frames.length - 1);
    if (!state.renderFailed) el("notice").hidden = true;
    seek(0);
    if (start.tracker === "b") button("ukf").click();
    if (start.track !== undefined) state.selected = start.track;
    if (start.frame !== undefined) seek(Math.min(start.frame, history.frames.length - 1));
  }

  // Recordings arrive from the file picker or drag and drop.
  async function loadSession(source: Blob) {
    const { token } = loader.begin();
    try {
      if (source.size > MAX_RECORDING_BYTES) throw Error("32 MiB maximum");
      const buf = await source.arrayBuffer();
      if (!loader.isCurrent(token)) return;
      commitSession(buf);
    } catch (e) {
      if (!loader.isCurrent(token) || isAbortError(e)) return;
      hideLoadingNotice();
      if (viewerMode === "widget") {
        el("notice").textContent = "Cannot open session. " + e;
        el("notice").hidden = false;
      } else alert("Cannot open session. " + e);
    } finally {
      loader.finish(token);
    }
  }

  file.onchange = () => {
    const source = file.files?.[0];
    file.value = "";
    if (source) void loadSession(source);
  };
  document.addEventListener("dragover", (e) => {
    if (e.dataTransfer?.types.includes("Files")) e.preventDefault();
  });
  document.addEventListener("drop", (e) => {
    const source = e.dataTransfer?.files[0];
    if (!source) return;
    e.preventDefault();
    void loadSession(source);
  });

  // Stream a recording over http(s), e.g. a bundled sample or a shared link, bounded to 32 MiB.
  async function openRecording(url: URL, start?: DeepLink) {
    if (!["http:", "https:"].includes(url.protocol)) throw Error("Use an http or https URL");
    const { token, signal } = loader.begin();
    showLoadingNotice("Loading recording…");
    try {
      const response = await fetch(url, { signal });
      if (!loader.isCurrent(token)) {
        await response.body?.cancel().catch(() => {});
        return false;
      }
      if (!response.ok) {
        await response.body?.cancel().catch(() => {});
        throw Error("HTTP " + response.status);
      }
      const buf = await readBoundedResponse(response, MAX_RECORDING_BYTES, signal);
      if (!loader.isCurrent(token)) return false;
      commitSession(buf, start);
      return true;
    } catch (e) {
      if (!loader.isCurrent(token) || isAbortError(e)) return false;
      hideLoadingNotice();
      throw e;
    } finally {
      loader.finish(token);
    }
  }

  load = openRecording;

  // Embedded replay data or postMessage delivery from a notebook parent frame.
  if (viewerMode === "widget") {
    const embedded = document.getElementById("embedded-recording");
    if (embedded) {
      const text = embedded.textContent ?? "";
      embedded.remove();
      try {
        void loadSession(new Blob([decodeBase64(text)]));
      } catch (e) {
        if (!state.renderFailed) {
          el("notice").textContent = "Cannot open session. " + e;
          el("notice").hidden = false;
        }
      }
    } else {
      const receive = (event: MessageEvent) => {
        if (event.source !== window.parent || !(event.data instanceof ArrayBuffer)) return;
        window.removeEventListener("message", receive);
        void loadSession(new Blob([event.data]));
      };
      window.addEventListener("message", receive);
    }
  }
  const shared = viewerMode === "file"
    ? "/recording.ssr" : new URLSearchParams(location.search).get("recording");
  if (shared)
    openRecording(new URL(shared, location.href), parseDeepLink(location.search)).catch((e) => {
      if (state.renderFailed) return;
      // The message stays on the page, because nothing else is there to see.
      el("notice").textContent = "This recording could not be opened (" + (e instanceof Error ? e.message : e) +
        "). Check the link, or pick a recording from Samples";
      el("notice").hidden = false;
    });
  const samples = el("samples") as HTMLSelectElement;
  const { keep, showMenu } = filterSampleNames(
    [...samples.options].map((o) => o.value),
    bundled,
  );
  for (const option of [...samples.options]) {
    if (option.value && !keep.has(option.value)) option.remove();
  }
  samples.hidden = !showMenu;
  samples.onchange = async () => {
    const name = samples.value;
    samples.value = "";
    if (!name) return;
    try {
      await openSample(name);
    } catch (e) {
      alert("Cannot load sample. " + e);
    }
  };
}
