import { interval } from "./consistency.ts";
import shader from "./gaussian.wgsl?raw";
import { type Metadata, decode, eigen, saveSession, openSession } from "./frame.ts";
import { HistoryBuffer, review, csv, type Frame } from "./history.ts";

const el = (id: string) => document.getElementById(id)!;
let renderFailed = false;
function showFailure(reason: string) {
  renderFailed = true;
  el("notice").textContent = reason + " · Reload to retry";
  el("notice").hidden = false;
}
const canvas = document.querySelector("canvas")!;
const pick = el("pick") as HTMLSelectElement,
  slider = document.querySelector<HTMLInputElement>("input[type=range]")!;
const history = new HistoryBuffer();
let connected = false,
  selected = 1;
let following = false,
  trails = true,
  peaks: number[] = [];
const button = (id: string) => el(id) as HTMLButtonElement;
let ukf = false,
  showTruth = true,
  recorded = false,
  revision = 0;
let liveMetadata: Metadata = {}, fileMetadata: Metadata = {};
function showSource() {
  const credit = (recorded ? fileMetadata : liveMetadata).attribution;
  el("credit").textContent = typeof credit === "string" ? clean(credit, 96) : "";
  const { scenario, seed, mode } = recorded ? fileMetadata : liveMetadata;
  el("scenario").textContent = scenario === "linear" || scenario === "radar"
    ? (mode === "live" ? "LIVE \u00b7 " : "") + scenario.toUpperCase() + (Number.isInteger(seed) ? " · seed " + seed : "")
    : (typeof scenario === "string"
        ? scenario.replace(/[^a-z0-9 _.-]/gi, "").trim().slice(0, 32)
        : "") || "UNKNOWN SOURCE";
}
function choose(sigma: boolean) {
  const frame = history.frames[history.cursor];
  const from = frame?.pair && frame.tracks.find((t) => t.id === selected);
  ukf = sigma;
  for (const f of new Set([...history.live, ...history.frames])) {
    if (f.pair) Object.assign(f, f.pair[Number(ukf)]);
    else f.tracks = ukf && f.sigma ? f.sigma : f.ekf;
  }
  // Independent trackers share no IDs: keep the nearest track instead.
  if (from) {
    const p = pos(from.mean);
    let best = Infinity;
    for (const t of frame.tracks) {
      const d = Math.hypot(...pos(t.mean).map((v, k) => v - p[k]));
      if (d < best) [best, selected] = [d, t.id];
    }
  }
  button("ekf").ariaPressed = String(!ukf);
  button("ukf").ariaPressed = String(ukf);
  revision++;
}
button("ukf").onclick = () => choose(true);
button("ekf").onclick = () => choose(false);
button("truth").onclick = () => {
  showTruth = !showTruth;
  button("truth").ariaPressed = String(showTruth);
};
button("save").onclick = () => {
  const link = document.createElement("a");
  try {
    link.href = URL.createObjectURL(saveSession(
      history.frames, recorded ? fileMetadata : liveMetadata, recorded ? "file" : "live",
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
    const session = openSession(await source.arrayBuffer(), ukf);
    history.frames = session.frames;
    fileMetadata = session.metadata;
    recorded = true;
    autoFit = true;
    showSource();
    slider.max = String(history.frames.length - 1);
    if (!renderFailed) el("notice").hidden = true;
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
function follow(on: boolean) {
  following = on;
  button("follow").ariaPressed = String(on);
  if (on) range = 1550 * baseScale;
}
button("follow").onclick = () => { autoFit = false; follow(!following); };
button("trail").onclick = () => {
  trails = !trails;
  button("trail").ariaPressed = String(trails);
};
button("export").onclick = () => {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(
    new Blob([csv(history.frames, selected)], { type: "text/csv" }),
  );
  a.download = nameOf(selected).replace(/[\\/:*?"<>|]/g, "_") + ".csv";
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
};
function seek(index: number) {
  history.seek(index);
  playback(false);
}
button("previous").onclick = () =>
  seek(peaks.filter((p) => p < history.cursor).at(-1) ?? history.cursor);
button("next").onclick = () =>
  seek(peaks.find((p) => p > history.cursor) ?? history.cursor);
document.addEventListener("keydown", (e) => {
  if (
    e.target instanceof HTMLSelectElement ||
    e.target instanceof HTMLInputElement
  )
    return;
  if (e.code === "Space" && !(e.target instanceof HTMLButtonElement)) {
    e.preventDefault();
    playback(!history.playing);
  }
  if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
    e.preventDefault();
    seek(history.cursor + (e.key === "ArrowRight" ? 1 : -1));
  }
});
function clean(value: string, length = 16) {
  return Array.from(value.replace(/[\p{C}\p{Zl}\p{Zp}]/gu, "").trim()).slice(0, length).join("");
}
function mergeLabels(old: unknown, incoming: unknown) {
  const labels = new Map<string, string>();
  for (const source of [old, incoming]) {
    if (!source || typeof source !== "object" || Array.isArray(source)) continue;
    for (const [id, value] of Object.entries(source)) {
      if (!/^\d{1,10}$/.test(id) || typeof value !== "string") continue;
      const name = clean(value);
      if (name) {
        labels.delete(id);
        labels.set(id, name);
      }
    }
  }
  const encoder = new TextEncoder();
  let bytes = 0, count = 0;
  const result: Record<string, string> = {};
  for (const [id, name] of [...labels].reverse()) {
    bytes += encoder.encode(JSON.stringify(name)).length + id.length + 4;
    if (bytes > 30000 || count++ >= 2048) break;
    result[id] = name;
  }
  return result;
}
function trackLabels() {
  const data = recorded ? fileMetadata : liveMetadata;
  return ukf && history.frames[history.cursor]?.pair ? data.compare_labels : data.labels;
}

let labelChoice: boolean | undefined;
button("labels").onclick = () => {
  labelChoice = button("labels").ariaPressed !== "true";
  revision++;
};

function nameOf(id: number) {
  const value = (trackLabels() as Record<string, unknown> | undefined)?.[id];
  return (typeof value === "string" && clean(value)) || "T-" + String(id).padStart(2, "0");
}
function playback(on: boolean) {
  history.playing = on;
  el("pause").textContent = on ? "Ⅱ" : "▶";
  el("pause").ariaLabel = on ? "Pause" : "Replay";
}
el("pause").onclick = () => playback(!history.playing);
slider.oninput = () => seek(+slider.value);
el("live").onclick = () => {
  if (recorded) autoFit = true;
  recorded = false;
  history.resumeLive();
  showSource();
  slider.max = String(Math.max(0, history.frames.length - 1));
  playback(true);
};
pick.onchange = () => (selected = +pick.value);
function connect() {
  let ws: WebSocket;
  try {
    const url = new URL(new URLSearchParams(location.search).get("producer")
      ?? "ws://127.0.0.1:8765/compare");
    if (!["ws:", "wss:"].includes(url.protocol)) throw Error();
    ws = new WebSocket(url);
  } catch {
    el("notice").textContent = "Invalid producer URL - Use ws:// or wss://";
    el("notice").hidden = false;
    return;
  }
  ws.onopen = () => {
    metadataPending = true;
    liveMetadata = {};
    showSource();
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
          if (data[key] || liveMetadata[key]) data[key] = mergeLabels(liveMetadata[key], data[key]);
        liveMetadata = data;
        if (!recorded) revision++;
        if (data.status === "computing" && !connected && !recorded && !renderFailed)
          el("notice").textContent = "Computing tracks - waiting for the first frame";
        showSource();
      }
    } catch {
      // Custom producers may only provide the WebSocket stream.
    } finally {
      if (ws.readyState === WebSocket.OPEN) {
        metadataPending = false;
        setTimeout(refresh, 2000);
      }
    }
  };
  ws.binaryType = "arraybuffer";
  ws.onmessage = (e) => {
    let frame: Frame;
    try {
      if (!(e.data instanceof ArrayBuffer))
        throw Error("Expected binary frame");
      frame = decode(e.data, ukf);
    } catch (error) {
      console.warn("Skipping invalid telemetry", error);
      return;
    }
    connected = true;
    if (!renderFailed) el("notice").hidden = true;
    history.push(frame);
    slider.max = String(history.frames.length - 1);
  };
  ws.onclose = () => {
    connected = false;
    if (!renderFailed && !recorded) {
      el("notice").textContent = "No producer at " + new URL(ws.url).host +
        " - retrying. Open a sample, drop an .ssr recording, or start a producer";
      el("notice").hidden = false;
    }
    setTimeout(connect, 1500);
  };
}
let endTimer = 0;
function trackerSummary(pair: NonNullable<Frame["pair"]>) {
  const { filters } = recorded ? fileMetadata : liveMetadata;
  const withTruth = pair.some((side) => side.truth && side.tracks.length);
  const columns = pair.map(({ tracks, truth }, i) => {
    const name = Array.isArray(filters) && filters[i];
    button(i ? "ukf" : "ekf").textContent =
      typeof name === "string" && name.trim() ? name : "AB"[i];
    const column = document.createElement("div");
    const lines = [tracks.length + " tracks", tracks.filter(t => t.flags & 1).length + " alerts"];
    if (withTruth) {
      let count = 0, score = 0, distance = 0;
      truth?.forEach((row, j) => {
        if (!row) return;
        count++;
        score += tracks[j].nees;
        distance += Math.hypot(...pos(tracks[j].mean).map((x, k) => x - row[k * 2]));
      });
      lines.push(count + " matched",
        "ANEES " + (count && Number.isFinite(score) ? (score / count).toFixed(2) : "-"),
        "95% " + (count ? interval(count).map(x => x.toFixed(2)).join("-") : "-"),
        "Mean " + (count ? (distance / count).toFixed(1) + " m" : "-"));
    }
    column.textContent = lines.join("\n");
    return column;
  });
  el("summary").replaceChildren(...columns);
}

let pickerIds: number[] = [];
function inspect(frame: Frame) {
  const { cursor } = history;
  const tracks = frame.tracks;
  if (
    pickerIds.length !== tracks.length ||
    tracks.some((t, i) => pickerIds[i] !== t.id || pick.options[i]?.text !== nameOf(t.id))
  ) {
    pickerIds = tracks.map((t) => t.id);
    pick.replaceChildren(
      ...tracks.map((t) => new Option(nameOf(t.id), String(t.id))),
    );
  }
  el("count").textContent = String(tracks.length);
  slider.value = String(cursor);
  el("time").textContent = frame.time.toFixed(2) + " s";
  const t = tracks.find((t) => t.id === selected) ?? tracks[0];
  pick.disabled = button("export").disabled = !t;
  for (const section of document.querySelectorAll<HTMLElement>("aside section ~ section"))
    section.hidden = !t;
  const i = tracks.indexOf(t),
    actual = frame.truth?.[i];
  const matched = frame.truth?.filter(Boolean).length ?? 0;
  el("compare").hidden = !frame.pair && !matched;
  el("filters").hidden = !frame.pair && !frame.sigma;
  el("filterTitle").textContent = frame.pair ? "SELECT TRACKER" : "3D ERROR · SELECT FILTER";
  el("summary").hidden = !frame.pair;
  for (const id of ["delta", "anees", "bounds"]) el(id).hidden = !!frame.pair;
  if (frame.pair) trackerSummary(frame.pair);
  else if (frame.sigma && !actual) {
    button("ekf").textContent = "EKF";
    button("ukf").textContent = "UKF";
  }
  el("nees").hidden = !actual;
  button("truth").disabled = !actual;
  button("save").disabled = false;
  if (!t) {
    el("state").textContent = "No tracks";
    el("motion").textContent = "";
    return;
  }
  if (matched) {
    const format = (x: number) => Number.isFinite(x) ? x.toFixed(2) : "\u2014";
    const average = (rows: typeof tracks) =>
      format(rows.reduce((sum, row, j) =>
        sum + (frame.truth?.[j] ? row.nees : 0), 0) / matched);
    el("nees").textContent = "NEES " + format(t.nees) + " (95% 1.24-14.45)";
    el("anees").textContent = frame.sigma
      ? "ANEES  EKF " + average(frame.ekf) + " / UKF " + average(frame.sigma)
      : "ANEES " + average(tracks);
    el("bounds").textContent =
      "95% " + matched + (frame.sigma ? " TRACKS  " : " MATCHED  ") +
      interval(matched).map(format).join("-");
  }
  if (actual && frame.sigma) {
    const error = (mean: ArrayLike<number>) =>
      Math.hypot(...pos(mean).map((v, j) => v - actual[j * 2]));
    const a = error(frame.ekf[i].mean),
      b = error(frame.sigma[i].mean);
    el("ekf").textContent = "EKF " + a.toFixed(1) + " m";
    el("ukf").textContent = "UKF " + b.toFixed(1) + " m";
    el("delta").textContent = "Δ ERROR  " + Math.abs(a - b).toFixed(2) + " m";
  }
  el("motion").textContent =
    nameOf(t.id) +
    "   ·   " +
    Math.hypot(t.mean[1], t.mean[3], t.mean[5]).toFixed(1) +
    " m/s   ·   Dashed line = 3 s projection";
  pick.value = String(selected);
  el("state").innerHTML =
    (frame.pair ? "TRACKER " + (ukf ? "B" : "A") : t.type === 1 ? "EKF" : t.type === 2 ? "UKF" : "FILTER " + t.type) +
    " &nbsp; / &nbsp; " +
    (t.flags & 2 ? "\u25cc COASTING" : t.flags & 1 ? '<span class="warn">⚠ HIGH ANIS</span>' : "● NOMINAL");
  document.querySelector("tbody")!.innerHTML = ["E", "N", "U"]
    .map(
      (a, i) =>
        "<tr><td>" +
        a +
        "</td><td>" +
        t.mean[i * 2].toFixed(1) +
        "</td><td>" +
        t.mean[i * 2 + 1].toFixed(2) +
        "</td></tr>",
    )
    .join("");
  el("eig").textContent = eigen(t.cov)
    .map((v) => v.toFixed(0))
    .join("  ·  ");
  const metric = (label: string, x: number, y: number) =>
    "<div><span>" +
    label +
    '</span><span class="' +
    (x > y ? "warn" : "") +
    '">' +
    x.toFixed(2) +
    " / " +
    y.toFixed(2) +
    "</span></div>";
  el("metrics").style.filter = t.flags & 2 ? "grayscale(1) opacity(.55)" : "";
  el("metrics").innerHTML =
    metric("NIS", t.nis, 7.8147279) + metric("ANIS", t.avg, t.limit);
  drawPlot(frame);
}

const modes = [...document.querySelectorAll<HTMLButtonElement>("#modes button")];
let mode = "ANIS";
for (const option of modes) option.onclick = () => {
  if (mode === option.textContent) return;
  mode = option.textContent!;
  drawPlot(history.frames[history.cursor]);
};

function drawPlot(frame: Frame) {
  const { frames, cursor } = history;
  type Track = Frame["tracks"][number];
  const samples: { track: Track; truth?: Float32Array; other?: Track }[] = [];
  for (let age = 0; age <= Math.min(99, cursor); age++) {
    const f = frames[cursor - age];
    const i = f.tracks.findIndex(t => t.id === selected);
    if (i < 0 || f.seq + age !== frame.seq) break;
    samples.push({
      track: f.tracks[i], truth: f.truth?.[i],
      other: f.sigma && (ukf ? f.ekf : f.sigma)[i],
    });
  }
  samples.reverse();
  const matched = samples.some(s => s.truth);
  if (!matched) mode = "ANIS";
  for (const option of modes) {
    option.disabled = !matched && option.textContent !== "ANIS";
    option.ariaPressed = String(option.textContent === mode);
  }
  const series = (key: "track" | "other") => samples.map(s => {
    const t = s[key];
    if (!t) return NaN;
    if (mode === "ANIS") return t.flags & 2 ? NaN : t.avg;
    if (mode === "NEES") return t.nees;
    const p = s.truth;
    return p ? Math.hypot(t.mean[0]-p[0], t.mean[2]-p[2], t.mean[4]-p[4]) : NaN;
  });
  const primary = series("track"), secondary = frame.sigma ? series("other") : [];
  const limits = mode === "ANIS" ? samples.map(s => s.track.limit) : [];
  const maximum = Math.max(mode === "NEES" ? 14.449 : mode === "ANIS" ? 6 : 0.001,
    ...limits, ...primary.filter(Number.isFinite), ...secondary.filter(Number.isFinite));
  const y = (value: number) => 66 - 63 * value / maximum;
  function path(values: number[], style: string) {
    let d = "", start = true;
    values.forEach((value, i) => {
      if (!Number.isFinite(value)) { start = true; return; }
      d += (start ? "M" : "L") + (100 - values.length + i) * 2.2 + "," + y(value);
      if (start) d += "h0";
      start = false;
    });
    return d ? `<path d="${d}" fill="none" stroke-width="1.6" stroke-linecap="round" ${style}/>` : "";
  }
  const reference = mode === "NEES"
    ? `<rect width="220" y="${y(14.449)}" height="${y(1.237)-y(14.449)}" fill="#ffc06a22" stroke="#ffc06a88"/>`
    : path(limits, 'stroke="#ffc06a" stroke-dasharray="4 4"');
  el("plot").innerHTML = reference + path(secondary, 'stroke="#b8caff" opacity=".55"') +
    path(primary, 'stroke="#66e6da"');
  const key = mode === "Error" ? "3D ERROR (m)" : mode === "NEES" ? "NEES · 95% BAND" : "ANIS";
  const span = samples.length ? frame.time - frames[cursor - samples.length + 1].time : 0;
  const seconds = span < 4.9 ? Number(span.toFixed(2)) : Math.round(span);
  el("plotKey").textContent = key + " / LAST " + seconds + " S" + (frame.sigma ? (ukf ? " · EKF faint" : " · UKF faint") : "");
}

let autoFit = true, metadataPending = true, baseScale = 1;
let origin = [0, 0, 0];
function isDemo() {
  const { scenario } = recorded ? fileMetadata : liveMetadata;
  return scenario === "linear" || scenario === "radar";
}
function fit(frame: Frame) {
  follow(false);
  const positions = frame.tracks.map(t => pos(t.mean));
  if (showTruth && frame.truth)
    for (const row of frame.truth) if (row) positions.push(pos(row));
  if (!positions.length) return reset();
  target = [0, 1, 2].map(i => {
    const axis = positions.map(p => p[i]);
    return (Math.min(...axis) + Math.max(...axis)) / 2;
  });
  // A single estimate still needs room for its covariance shell.
  const minimum = frame.tracks.length === 1 ? 3 * Math.sqrt(eigen(frame.tracks[0].cov)[0]) : 0;
  const radius = Math.max(2, minimum, ...positions.map(p =>
    Math.hypot(...p.map((v, i) => v - target[i]))));
  range = radius * 2.8;
  const w = canvas.clientWidth, h = canvas.clientHeight;
  if (w && h && !isDemo()) {
    // Solve perspective projection for distance, leaving 10% at each edge.
    const focal = Math.min(w, h) * 1.03;
    const { horizontal, vertical, forward } = cameraAxes();
    range = Math.max(2.8 * minimum, 5.6, radius * 1.35);
    for (const point of positions) {
      const delta = point.map((x, i) => x - target[i]);
      const span = Math.max(Math.abs(dot(delta, horizontal)) / w,
        Math.abs(dot(delta, vertical)) / h);
      range = Math.max(range, focal * span / 0.4 - dot(delta, forward));
    }
  }
  baseScale = range / 6550;
  origin = [target[0], target[1], 0];
}

let yaw = 0,
  pitch = 0,
  range = 0,
  target = [0, 0, 0],
  right: number[] = [],
  up: number[] = [],
  last = [0, 0],
  move = 0;
function cameraAxes() {
  const c = Math.cos(yaw), s = Math.sin(yaw), a = Math.cos(pitch), b = Math.sin(pitch);
  return { horizontal: [c, s, 0], vertical: [-s * b, c * b, a], forward: [-s * a, c * a, -b] };
}
function reset() {
  follow(false);
  yaw = 0.27;
  pitch = 0.74;
  baseScale = 1;
  origin = [0, 0, 0];
  range = 6550;
  target = [0, 0, -420];
}
reset();
el("reset").onclick = () => { autoFit = false; reset(); };
el("fit").onclick = () => {
  autoFit = false;
  const frame = history.frames[history.cursor];
  if (frame) fit(frame);
};
const points = new Float64Array(3 * 1024);
let pointSize = 0;
canvas.oncontextmenu = (e) => e.preventDefault();
canvas.onpointerdown = (e) => {
  canvas.setPointerCapture(e.pointerId);
  last = [e.clientX, e.clientY];
  move = 0;
};
canvas.onpointermove = (e) => {
  if (!canvas.hasPointerCapture(e.pointerId)) return;
  const dx = e.clientX - last[0],
    dy = e.clientY - last[1];
  last = [e.clientX, e.clientY];
  if (dx || dy) autoFit = false;
  move += Math.hypot(dx, dy);
  if (e.shiftKey || e.buttons !== 1) {
    follow(false);
    target = target.map(
      (v, i) =>
        v + ((dy * up[i] - dx * right[i]) * range) / canvas.clientHeight,
    );
  } else {
    yaw -= dx * 0.006;
    pitch = Math.max(0.06, Math.min(1.56, pitch + dy * 0.006));
  }
};
canvas.onpointerup = (e) => {
  if (move > 5) return;
  let best = 36;
  for (let i = 0; i < pointSize; i += 3) {
    const d = Math.hypot(e.offsetX - points[i], e.offsetY - points[i + 1]);
    if (d < best) {
      best = d;
      selected = points[i + 2];
    }
  }
};
canvas.onwheel = (e) => {
  e.preventDefault();
  autoFit = false;
  range = Math.min(18000 * baseScale, Math.max(140 * baseScale, range * Math.exp(0.001 * e.deltaY)));
};
const dot = (a: number[], b: number[]) =>
  a.reduce((s, v, i) => s + v * b[i], 0);
const pos = (m: ArrayLike<number>) => [m[0], m[2], m[4]];
// 18,724 segments cover the grid (1,830), 1,024 drops + diamonds + ticks (6,144) and selection (<700).
const lines = new Float32Array(1024 * 1024 / 4);
let lineSize = 0;
const blue = [0.25, 0.61, 0.77];
function line(
  a: number[],
  b: number[],
  alpha: number,
  color = blue,
) {
  lines.set(a, lineSize);
  lines.set(color, lineSize + 3);
  lines[lineSize + 6] = alpha;
  lines.set(b, lineSize + 7);
  lines.set(color, lineSize + 10);
  lines[lineSize + 13] = alpha;
  lineSize += 14;
}
const corners = Array.from({ length: 4 }, () => [0, 0, 0]);
const tip = [0, 0, 0], nominal = [0.23, 0.9, 1], alertColor = [1, 0.67, 0.22], coast = [0.47, 0.61, 0.72];
function marker(t: Frame["tracks"][number], p: number[], pixel: number) {
  // Approximate the 2-sigma diameter using the widest coordinate axis.
  if (4 * Math.sqrt(Math.max(t.cov[0], t.cov[3], t.cov[5])) >= 7 * pixel) return;
  const color = t.flags & 2 ? coast : t.flags & 1 ? alertColor : nominal;
  const r = pixel * (t.flags & 2 ? 3 : 3.5);
  for (let i = 0; i < 3; i++) {
    corners[0][i] = p[i] + right[i] * r;
    corners[1][i] = p[i] + up[i] * r;
    corners[2][i] = p[i] - right[i] * r;
    corners[3][i] = p[i] - up[i] * r;
  }
  for (let i = 0; i < 4; i++) line(corners[i], corners[(i + 1) % 4], 1, color);
  const x = right[0] * t.mean[1] + right[1] * t.mean[3];
  const y = up[0] * t.mean[1] + up[1] * t.mean[3];
  const speed = Math.hypot(x, y);
  if (!speed) return;
  for (let i = 0; i < 3; i++)
    tip[i] = p[i] + (right[i] * x + up[i] * y) * 13 * pixel / speed;
  line(p, tip, 1, color);
}
function motion(t: Frame["tracks"][number]) {
  const { frames, cursor } = history;
  const p = pos(t.mean),
    velocity = [t.mean[1], t.mean[3], t.mean[5]];
  const projected = (dt: number) => p.map((v, i) => v + dt * velocity[i]);
  const frame = frames[cursor],
    index = frame.tracks.indexOf(t);
  const actual = frame.truth?.[index];
  if (showTruth && actual) {
    const violet = [0.9, 0.66, 1],
      center = pos(actual);
    line(center, p, 0.65, violet);
    for (let j = 0; j < 3; j++) {
      const left = center.slice(),
        right = center.slice();
      left[j] -= 42 * range / 6550;
      right[j] += 42 * range / 6550;
      line(left, right, 1, violet);
    }
    let end = center;
    for (let age = 1; trails && age <= Math.min(240, cursor); age++) {
      const previous = frames[cursor - age];
      const state =
        previous.truth?.[previous.tracks.findIndex((v) => v.id === t.id)];
      if (!state || previous.seq + age !== frame.seq) break;
      const start = pos(state);
      line(start, end, 0.95, violet);
      end = start;
    }
  }
  for (let i = 0; i < 12; i++)
    line(projected(i / 4), projected(i / 4 + 0.14), 0.95, [0.82, 0.95, 1]);
  if (!trails) return;
  let last = p;
  for (let age = 1; age <= Math.min(cursor, 240); age++) {
    const f = frames[cursor - age];
    if (f.seq + age !== frames[cursor].seq) break;
    const sample = f.tracks.find((v) => v.id === t.id);
    if (!sample) break;
    const point = pos(sample.mean);
    line(
      last,
      point,
      1 - age / 300,
      sample.flags & 1 ? [1, 0.65, 0.2] : [0.28, 1, 0.84],
    );
    last = point;
  }
}
function circle(x: number, y: number, z: number, r: number, alpha: number) {
  const start = [x + r, y, z], end = [0, 0, z];
  for (let i = 1; i <= 192; i++) {
    end[0] = x + r * Math.cos((i * Math.PI) / 96);
    end[1] = y + r * Math.sin((i * Math.PI) / 96);
    line(start, end, alpha);
    start[0] = end[0];
    start[1] = end[1];
  }
}
let fixed = 0, step = 0, gridOrigin = origin;
function updateGrid() {
  const raw = range / 65.5;
  const unit = 10 ** Math.floor(Math.log10(raw));
  const next = unit * (raw < 1.5 * unit ? 1 : raw < 3.5 * unit ? 2 : raw < 7.5 * unit ? 5 : 10);
  // Keep a stable grid while panning until the focus approaches its edge.
  if (Math.max(Math.abs(target[0] - origin[0]), Math.abs(target[1] - origin[1])) > 20 * next)
    origin = [target[0], target[1], 0];
  if (next === step && gridOrigin === origin) return false;
  step = next;
  gridOrigin = origin;
  const [x, y] = origin, half = 25 * step;
  lineSize = 0;
  for (let i = -25; i <= 25; i++) {
    const alpha = i === 0 ? 0.62 : i % 5 === 0 ? 0.28 : 0.09;
    line([x+i*step, y-half, 0], [x+i*step, y+half, 0], alpha);
    line([x-half, y+i*step, 0], [x+half, y+i*step, 0], alpha);
  }
  for (let i = 1; i <= 4; i++) circle(x, y, i * 2.5 * step, 5 * step, 0.15);
  for (let i = 1; i <= 5; i++) circle(x, y, 0, i * 5 * step, 0.22);
  fixed = lineSize;
  const km = half >= 500, width = +(2 * half / (km ? 1000 : 1)).toPrecision(3);
  el("extent").textContent = `${width} × ${width} ${km ? "KM" : "M"}`;
  return true;
}

async function start() {
  const adapter = await navigator.gpu?.requestAdapter();
  if (!adapter)
    throw Error("WebGPU unavailable · Use a WebGPU-enabled browser");
  const device = await adapter.requestDevice();
  let lost = false;
  device.lost.then((info) => {
    lost = true;
    showFailure("WebGPU device lost (" + info.reason + ") " + info.message);
  });
  device.addEventListener("uncapturederror", (event) =>
    showFailure(event.error.message),
  );
  const ctx = canvas.getContext("webgpu")!;
  const format = navigator.gpu.getPreferredCanvasFormat();
  ctx.configure({ device, format, alphaMode: "opaque" });
  const module = device.createShaderModule({ code: shader });
  for (const m of (await module.getCompilationInfo()).messages)
    if (m.type === "error") throw Error(m.lineNum + " " + m.message);
  const buffer = (size: number, usage: number) =>
    device.createBuffer({ size, usage: usage | GPUBufferUsage.COPY_DST });
  const camera = buffer(64, GPUBufferUsage.UNIFORM),
    data = buffer(48 * 1024, GPUBufferUsage.STORAGE),
    mesh = buffer(lines.byteLength, GPUBufferUsage.VERTEX);

  const uniforms = new Float32Array(16), values = new Float32Array(12 * 1024);
  const tracks: Frame["tracks"] = [], sorted: number[] = [];
  const p = [0, 0, 0], ground = [0, 0, 0], v = [0, 0, 0];
  const occupied = new Set<number>();
  let lastTags = "", lastEvents = "";
  let sceneDirty = true, lastYaw = NaN, lastPitch = NaN, lastRange = NaN,
    lastTarget = target, lastWidth = 0, lastHeight = 0, lastTruth = showTruth,
    lastTrails = trails, lastFollow = following;
  async function pipeline(grid: boolean) {
    const pipeline = await device.createRenderPipelineAsync({
      layout: "auto",
      vertex: {
        module,
        entryPoint: grid ? "grid" : "cube",
        buffers: grid
          ? [
              {
                arrayStride: 28,
                attributes: [
                  { shaderLocation: 0, offset: 0, format: "float32x3" },
                  { shaderLocation: 1, offset: 12, format: "float32x4" },
                ],
              },
            ]
          : [],
      },
      primitive: grid
        ? { topology: "line-list" }
        : { topology: "triangle-strip", cullMode: "back" },
      fragment: {
        module,
        entryPoint: grid ? "ink" : "gaussian",
        targets: [
          {
            format,
            blend: {
              color: {
                srcFactor: "src-alpha",
                dstFactor: "one-minus-src-alpha",
              },
              alpha: { srcFactor: "one", dstFactor: "one-minus-src-alpha" },
            },
          },
        ],
      },
    });
    const group = device.createBindGroup({
      layout: pipeline.getBindGroupLayout(0),
      entries: (grid ? [camera] : [camera, data]).map((buffer, binding) => ({
        binding,
        resource: { buffer },
      })),
    });
    return (pass: GPURenderPassEncoder) => {
      pass.setPipeline(pipeline);
      pass.setBindGroup(0, group);
    };
  }
  const grid = await pipeline(true),
    clouds = await pipeline(false);
  connect();
  const samples: number[] = [];
  let latest: Frame | undefined,
    seen = revision;
  let prev = performance.now(),
    acc = 0,
    old: Frame | undefined,
    oldId = 0;
  function draw(now: number) {
    if (lost) return;
    requestAnimationFrame(draw);
    try {
      drawFrame(now);
    } catch (error) {
      showFailure("Rendering failed · " + String(error));
    }
  }
  function drawFrame(now: number) {
    const dt = now - prev;
    prev = now;
    samples.push(dt);
    if (samples.length > 120) samples.shift();
    const { frames, playing } = history;
    if (playing && history.cursor < frames.length - 1) {
      acc += dt;
      history.cursor = Math.min(
        frames.length - 1,
        history.cursor + Math.floor(acc / 50),
      );
      acc %= 50;
    } else acc = 0;
    const cursor = history.cursor;
    if (playing && frames !== history.live && cursor === frames.length - 1)
      playback(false);
    const status = recorded
      ? history.playing
        ? "FILE ▶"
        : "FILE Ⅱ"
      : !connected
        ? "OFFLINE"
        : !playing
          ? "PAUSED"
          : cursor < frames.length - 1
            ? "REPLAY"
            : "● LIVE";
    if (el("status").textContent !== status) el("status").textContent = status;
    for (let i = 0; i < samples.length; i++) sorted[i] = samples[i];
    sorted.sort((a, b) => a - b);
    const perf = sorted[Math.ceil(samples.length * 0.95) - 1].toFixed(1);
    if (el("perf").textContent !== perf) el("perf").textContent = perf;
    const frame = frames[cursor];
    if (autoFit && frame?.tracks.length && (recorded || !metadataPending)) {
      autoFit = false;
      if (!isDemo()) fit(frame);
      else if (baseScale !== 1) reset();
      sceneDirty = true;
    }
    if (seen !== revision) {
      latest = old = undefined;
      seen = revision;
    }
    button("live").disabled = !history.live.length;
    if (frame && !frame.tracks.some((t) => t.id === selected)) {
      if (!recorded && history.atLive && old?.tracks.some((t) => t.id === selected)) {
        el("ended").textContent = nameOf(selected) + " ended";
        clearTimeout(endTimer);
        endTimer = window.setTimeout(() => (el("ended").textContent = ""), 2500);
      }
      if (frame.tracks.length) selected = frame.tracks[0].id;
    }
    if (frame && (latest !== frames.at(-1) || oldId !== selected ||
        Boolean(old?.tracks.length) !== Boolean(frame.tracks.length))) {
      latest = frames.at(-1);
      peaks = frame.tracks.length ? review(frames, selected).peaks : [];
      const events = peaks
        .map(
          (p) =>
            '<span style="left:' +
            (100 * p) / Math.max(1, frames.length - 1) +
            '%"></span>',
        )
        .join("");
      if (events !== lastEvents) el("events").innerHTML = lastEvents = events;
    }
    button("previous").disabled = !peaks.some((i) => i < cursor);
    button("next").disabled = !peaks.some((i) => i > cursor);
    if (frame && (old !== frame || oldId !== selected)) {
      sceneDirty = true;
      inspect(frame);
      old = frame;
      oldId = selected;
    }
    const w = canvas.clientWidth,
      h = canvas.clientHeight,
      dpr = devicePixelRatio;
    if (!w || !h) return;
    if (
      canvas.width !== Math.round(w * dpr) ||
      canvas.height !== Math.round(h * dpr)
    ) {
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
    }
    if (sceneDirty || yaw !== lastYaw || pitch !== lastPitch ||
        range !== lastRange || target !== lastTarget || w !== lastWidth ||
        h !== lastHeight || showTruth !== lastTruth || trails !== lastTrails ||
        following !== lastFollow) {
      const { horizontal, vertical, forward } = cameraAxes();
      right = horizontal;
      up = vertical;
      const focus = frame?.tracks.find((t) => t.id === selected);
      if (following && focus) target = pos(focus.mean);
      const eye = target.map((x, i) => x - range * forward[i]);
      const focal = Math.min(w, h) * 1.03;
      uniforms.set(eye);
      uniforms[4] = right[0];
      uniforms[5] = right[1];
      uniforms[7] = (2 * focal) / w;
      uniforms.set(up, 8);
      uniforms[11] = (2 * focal) / h;
      uniforms.set(forward, 12);
      const depth = (m: ArrayLike<number>) =>
        m[0] * forward[0] + m[2] * forward[1] + m[4] * forward[2];
      tracks.length = frame?.tracks.length ?? 0;
      for (let i = 0; i < tracks.length; i++) tracks[i] = frame.tracks[i];
      tracks.sort((x, y) => depth(y.mean) - depth(x.mean));
      let offset = 0;
      if (updateGrid()) device.queue.writeBuffer(mesh, 0, lines, 0, fixed);
      lineSize = fixed;
      if (focus) motion(focus);
      pointSize = 0;
      let tags = "";
      const eyeDepth = dot(eye, forward);
      const showMarkers = !isDemo() || range > 6550;
      const showLabels = labelChoice ?? (!!trackLabels() && tracks.length <= 80);
      button("labels").ariaPressed = String(showLabels);
      occupied.clear();
      function label(p: number[], text: string, id?: number, radius = 0, secondary = false) {
        for (let i = 0; i < 3; i++) v[i] = p[i] - eye[i];
        const z = dot(v, forward);
        if (z <= 0) return;
        const x = w / 2 + (dot(v, right) * focal) / z,
          y = h / 2 - (dot(v, up) * focal) / z;
        if (id !== undefined) {
          points[pointSize++] = x;
          points[pointSize++] = y;
          points[pointSize++] = id;
        }
        if (!text) return;
        const top = y - 18 - (radius * focal) / z;
        if (showLabels && x > -300 && x < w && top > -30 && top < h) {
          // Reserve small cells for the selected tag and scene annotations first.
          const left = Math.floor((x + 10) / 16);
          const end = Math.ceil((x + 10 + text.length * 7 + (secondary ? 0 : 28)) / 16);
          const row = Math.floor((top - (secondary ? 0 : 11)) / 8);
          const bottom = Math.ceil((top + 13) / 8);
          for (let j = row; j < bottom; j++)
            for (let i = left; i < end; i++)
              if (secondary && occupied.has(j * 65536 + i)) return;
          for (let j = row; j < bottom; j++)
            for (let i = left; i < end; i++) occupied.add(j * 65536 + i);
        } else if (secondary) return;
        tags +=
          '<span class="' +
          (secondary ? "track" : id !== undefined ? "selected" : "") +
          '" style="left:' +
          (x + 10) +
          "px;top:" +
          top +
          'px">' +
          text.replaceAll("&", "&amp;").replaceAll("<", "&lt;") +
          "</span>";
      }
      label([origin[0], origin[1] + 25 * step, 0], "N ↑");
      label([origin[0] + 25 * step, origin[1], 0], "E →");
      const actual = focus && frame.truth?.[frame.tracks.indexOf(focus)];
      if (showTruth && actual) {
        const truth = pos(actual);
        label(truth, "✛ TRUTH");
      }
      if (focus) {
        const center = pos(focus.mean);
        label(center, nameOf(focus.id) + " · " + Math.round(center[2]) + " m",
          focus.id, 3 * Math.sqrt(eigen(focus.cov)[0]));
      }
      for (const t of tracks) {
        ground[0] = p[0] = t.mean[0];
        ground[1] = p[1] = t.mean[2];
        p[2] = t.mean[4];
        const active = t.id === selected;
        values.set(p, offset);
        values[offset + 3] = t.flags & 3;
        values.set(t.lower, offset + 4);
        offset += 12;
        line(ground, p, active ? 0.88 : 0.32);
        if (active) circle(p[0], p[1], 0, 90 * range / 6550, 0.9);
        if (showMarkers) marker(t, p, (depth(t.mean) - eyeDepth) / focal);
        if (!active) label(p, showLabels ? nameOf(t.id) : "", t.id, 0, true);
      }
      if (tags !== lastTags) el("tags").innerHTML = lastTags = tags;
      if (lineSize > fixed)
        device.queue.writeBuffer(mesh, fixed * 4, lines, fixed, lineSize - fixed);
      if (offset) device.queue.writeBuffer(data, 0, values, 0, offset);
      lastYaw = yaw;
      lastPitch = pitch;
      lastRange = range;
      lastTarget = target;
      lastWidth = w;
      lastHeight = h;
      lastTruth = showTruth;
      lastTrails = trails;
      lastFollow = following;
      sceneDirty = false;
    }
    uniforms[3] = now * 0.001;
    device.queue.writeBuffer(camera, 0, uniforms);
    const encoder = device.createCommandEncoder();
    const pass = encoder.beginRenderPass({
      colorAttachments: [
        {
          view: ctx.getCurrentTexture().createView(),
          loadOp: "clear",
          clearValue: [0.025, 0.061, 0.098, 1],
          storeOp: "store",
        },
      ],
    });
    grid(pass);
    pass.setVertexBuffer(0, mesh);
    pass.draw(lineSize / 7);
    if (tracks.length) {
      clouds(pass);
      pass.draw(14, tracks.length);
    }
    pass.end();
    device.queue.submit([encoder.finish()]);
  }
  requestAnimationFrame(draw);
}
start().catch((e) => {
  showFailure(e.message);
  console.error(e);
});
