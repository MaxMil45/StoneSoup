import { button, el, slider } from "./dom.ts";
import { openSession, saveSession } from "./frame.ts";
import { showSource } from "./metadata.ts";
import { seek } from "./playback.ts";
import { history, state } from "./state.ts";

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
  button("open").onclick = () => file.click();
  // Recordings arrive from the file picker, drag and drop or the bundled samples.
  async function loadSession(source: Blob) {
    try {
      if (source.size > 32 * 1024 * 1024) throw Error("32 MiB maximum");
      const session = openSession(await source.arrayBuffer(), state.ukf);
      history.frames = session.frames;
      state.fileMetadata = session.metadata;
      state.recorded = true;
      state.autoFit = true;
      showSource();
      slider.max = String(history.frames.length - 1);
      if (!state.renderFailed) el("notice").hidden = true;
      seek(0);
    } catch (e) {
      alert("Cannot open session. " + e);
    }
  }
  file.onchange = () => {
    const source = file.files?.[0];
    file.value = "";
    if (source) loadSession(source);
  };
  document.addEventListener("dragover", (e) => {
    if (e.dataTransfer?.types.includes("Files")) e.preventDefault();
  });
  document.addEventListener("drop", (e) => {
    const source = e.dataTransfer?.files[0];
    if (!source) return;
    e.preventDefault();
    loadSession(source);
  });
  // Fetch a recording over http(s), e.g. a bundled sample or a shared link.
  async function openRecording(url: URL) {
    if (!["http:", "https:"].includes(url.protocol)) throw Error("Use an http or https URL");
    const response = await fetch(url);
    if (!response.ok) throw Error("HTTP " + response.status);
    await loadSession(await response.blob());
  }
  // ?recording=<url> opens a shared session on load, e.g. a raw GitHub file.
  const shared = new URLSearchParams(location.search).get("recording");
  if (shared)
    openRecording(new URL(shared, location.href)).catch((e) =>
      alert("Cannot open shared recording. " + e),
    );
  const samples = el("samples") as HTMLSelectElement;
  samples.onchange = async () => {
    const name = samples.value;
    samples.value = "";
    if (!name) return;
    try {
      // Relative URL so the viewer works from any base path, e.g. GitHub Pages.
      await openRecording(new URL("samples/" + name, location.href));
    } catch (e) {
      alert("Cannot load sample. " + e);
    }
  };
}
