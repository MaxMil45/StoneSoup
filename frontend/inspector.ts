import { type PlotMode, PLOT_HELP, summarizePlot } from "./a11y.ts";
import { captionMarks, showStory } from "./captions.ts";
import { claimBars, surpriseBar } from "./bars.ts";
import { band, ensemble, nisBound, type Verdict, verdict } from "./consistency.ts";
import { lostFramesBefore } from "./controller.ts";
import { pos } from "./camera.ts";
import { button, el, pick, remember, slider } from "./dom.ts";
import { lanes,destination } from "./lifecycle.ts";
import { seek } from "./playback.ts";
import { report } from "./report.ts";
import { eigen } from "./frame.ts";
import { type Frame, csv } from "./history.ts";
import { detectionSummary } from "./detectionOverlay.ts";
import { filterName } from "./filters.ts";
import {
  type FixResult,
  formatFixAlerts,
  formatFixNis,
  formatFixSize,
  fixRangeNote,
  parseFix,
} from "./fixResult.ts";
import { nameOf } from "./metadata.ts";
import { history, state } from "./state.ts";
import {
  type SortDir,
  type TrackSortKey,
  buildTrackRows,
  describeAlert,
  formatScore,
  nextSort,
  sortTrackRows,
} from "./tracksTable.ts";

function choose(sigma: boolean) {
  const frame = history.frames[history.cursor];
  const from = frame?.pair && frame.tracks.find((t) => t.id === state.selected);
  state.ukf = sigma;
  for (const f of new Set([...history.live, ...history.frames])) {
    if (f.pair) Object.assign(f, f.pair[Number(state.ukf)]);
    else f.tracks = state.ukf && f.sigma ? f.sigma : f.ekf;
  }
  // Independent trackers share no IDs: keep the nearest track instead.
  if (from) {
    const p = pos(from.mean);
    let best = Infinity;
    for (const t of frame.tracks) {
      const d = Math.hypot(...pos(t.mean).map((v, k) => v - p[k]));
      if (d < best) [best, state.selected] = [d, t.id];
    }
  }
  button("ekf").ariaPressed = String(!state.ukf);
  button("ukf").ariaPressed = String(state.ukf);
  state.revision++;
}

function pairName(i: number) {
  const { filters } = state.recorded ? state.fileMetadata : state.liveMetadata;
  const name = Array.isArray(filters) && filters[i];
  return typeof name === "string" && name.trim() ? name : "";
}

let summaryMarkup = "";
function trackerSummary(pair: NonNullable<Frame["pair"]>) {
  const withTruth = pair.some((side) => side.truth && side.tracks.length);
  const columns = pair.map(({ tracks, truth, scene }, i): [string, string][] => {
    button(i ? "ukf" : "ekf").textContent = pairName(i) || "AB"[i];
    const alerts = tracks.filter(t => t.flags & 1).length;
    const lines: [string, string][] = [["Alerts", alerts ? "\u26a0 " + alerts : "0"], ["Tracks", String(tracks.length)]];
    if (withTruth) {
      const stats = ensemble(tracks,truth);
      let count = 0, distance = 0;
      truth?.forEach((row, j) => {
        if (!row) return;
        count++;
        distance += Math.hypot(...pos(tracks[j].mean).map((x, k) => x - row[k * 2]));
      });
      lines.push(["Mean error", count ? (distance / count).toFixed(1) + " m" : "-"],
        ["Matched", String(count)],
        ["ANEES", Number.isFinite(stats.mean) ? stats.mean.toFixed(2) : "-"],
        ["95% range", stats.count ? stats.bounds.map(x => x.toFixed(2)).join("-") : "-"]);
    }
    if (scene)
      lines.push(["GOSPA", scene.gospa.toFixed(1) + " m"], ["Missed", String(scene.missed)],
        ["False", String(scene.false)], ["ID switches", String(scene.switches)]);
    return lines;
  });
  // One row per number, so the two trackers read across. Either side may lack truth or scene metrics.
  const names = [...new Set(columns.flatMap((lines) => lines.map(([name]) => name)))];
  const markup = names.map((name) => `<tr><th scope="row">${name}</th>` + columns.map((lines, i) => {
    const value = lines.find(([key]) => key === name)?.[1] ?? "-";
    return `<td class="${i === Number(state.ukf) ? "chosen" : ""}${value.startsWith("\u26a0") ? " warn" : ""}">${value}</td>`;
  }).join("") + "</tr>").join("");
  const heads = "<caption>All tracks, at this moment</caption><tr><td></td>" + [0, 1].map((i) =>
    `<th scope="col">${button(i ? "ukf" : "ekf").innerHTML}</th>`).join("") + "</tr>";
  if (summaryMarkup !== heads + markup) el("summary").innerHTML = summaryMarkup = heads + markup;
}

let pickerIds: number[] = [];
function updateLanes() {
  const frames = history.frames;
  const {spans,peaks,stops,switches} = lanes(frames,state.selected);
  const scale = 100/frames.length;
  const mark = (start:number,width:number,kind:string) =>
    `<span class="${kind}" style="left:${start*scale}%;width:${width*scale}%"></span>`;
  function bind(id:string, indices:number[], markup:string){
    const lane=button(id);
    lane.disabled=!indices.length;
    lane.hidden=id==="switches"&&!indices.length;
    if(lane.dataset.layout!==markup){lane.dataset.layout=markup;lane.innerHTML=markup;}
    function go(index:number|undefined){
      if(index===undefined)return;
      seek(index);
      if(id==="switches")state.sceneSeek=frames[index];
    }
    lane.onkeydown=e=>{
      if(["ArrowLeft","ArrowRight","Home","End"].includes(e.key)){
        e.preventDefault();
        e.stopPropagation();
        go(destination(indices,history.cursor,e.key));
      }
    };
    lane.onclick=e=>{
      if(!e.detail){go(destination(indices,history.cursor,"next"));return}
      const rect=lane.getBoundingClientRect();
      const pos=(e.clientX-rect.left)/rect.width*frames.length;
      if(id==="lifetime"){
        // A diamond is wider than its scan, so a click on any part of one goes to the peak.
        const reach=8*frames.length/rect.width;
        const span=spans.find(s=>s.start<=pos&&pos<s.end);
        if(span&&!peaks.some(p=>Math.abs(p-pos)<=reach)){go(Math.floor(pos));return}
        if(span)indices=peaks;
      }
      go(indices.reduce((a,b)=>Math.abs(b-pos)<Math.abs(a-pos)?b:a));
    };
  }
  bind("lifetime",stops,spans.map(s=>mark(s.start,s.end-s.start,s.coast?"coast":"active")).join("")+
    peaks.map(i=>mark(i,0,"peak")).join("")+captionMarks().map(i=>mark(i,0,"caption")).join(""));
  bind("switches",switches,switches.map(i=>mark(i,0,"switch")).join(""));
}

function showVerdict({ tone, title, words }: Verdict, markup: string) {
  el("verdict").className = el("verdictBar").className = tone;
  el("verdictTitle").textContent = title;
  el("plain").textContent = words.replace(/^./gm, (c) => c.toUpperCase());
  el("verdictBars").innerHTML = markup;
  const name = pick.selectedOptions[0]?.text;
  el("verdictBar").textContent = (name && tone !== "idle" ? name + " \u00b7 " : "") + title + " \u203a";
}

const DIAG_CAUSE = ["", "turn", "turn", "offset", "noise", "bearing", "range", "clock"];
let fixRaw: unknown, fixSession: unknown, fixCached: FixResult | undefined, fixKey: string | undefined;

function textNode<K extends keyof HTMLElementTagNameMap>(tag: K, className: string, content: string) {
  const out = document.createElement(tag);
  if (className) out.className = className;
  out.textContent = content;
  return out;
}

function showFixResult(track?: Frame["tracks"][number]) {
  const meta = state.recorded ? state.fileMetadata : state.liveMetadata;
  if (meta.fix !== fixRaw || meta.session_id !== fixSession) {
    fixRaw = meta.fix;
    fixSession = meta.session_id;
    fixCached = parseFix(meta.fix, meta.session_id);
    fixKey = undefined;
  }
  const box = el("fixResult");
  if (!fixCached) {
    box.hidden = true;
    fixKey = undefined;
    return;
  }
  const trackCause = track && track.flags & 1 ? (DIAG_CAUSE[track.cause ?? 0] ?? "") : "";
  const mismatch = trackCause && fixCached.cause && trackCause !== fixCached.cause ? trackCause : "";
  const key = `${mismatch}|${fixCached.verdict}|${fixCached.cause ?? ""}|${fixCached.reason}`;
  box.hidden = false;
  if (fixKey === key) return;
  fixKey = key;
  box.className = fixCached.tone;
  const parts: HTMLElement[] = [
    textNode("div", "fix-head", "Fix check \u00b7 " + (fixCached.cause ? "cause: " + fixCached.cause : "no likely cause") +
      (mismatch ? ` (this track suggests ${mismatch})` : "")),
    textNode("h3", "fix-verdict", fixCached.verdict),
  ];
  parts.push(textNode("p", "fix-big", "Alerts " + formatFixAlerts(fixCached.before) + " \u2192 " + formatFixAlerts(fixCached.after, "not run")));
  if (fixCached.reason) parts.push(textNode("p", "fix-reason", fixCached.reason));
  const dl = document.createElement("dl");
  dl.className = "fix-dl";
  const row = (label: string, value: string) => dl.append(textNode("dt", "", label), textNode("dd", "", value));
  if (fixCached.change || fixCached.cause) row("Size", formatFixSize(fixCached.change));
  row("NIS/DOF", formatFixNis(fixCached.before) + " \u2192 " + formatFixNis(fixCached.after, "not run"));
  const scope = [
    fixCached.run,
    fixCached.sensor ? "sensor " + fixCached.sensor : "",
    fixCached.scans ? `scans ${fixCached.scans[0]}\u2013${fixCached.scans[1]}` : "",
  ].filter(Boolean).join(" \u00b7 ");
  if (scope) row("Run", scope);
  parts.push(dl);
  const rangeNote = fixRangeNote(fixCached.change);
  if (rangeNote) parts.push(textNode("p", "fix-note", rangeNote));
  parts.push(textNode("p", "fix-foot", "A fit to this run, not proof of the cause. How often it is right was measured on simulated data only."));
  box.replaceChildren(...parts);
}

export function inspect(frame: Frame) {
  document.body.classList.remove("empty");
  showStory();
  updateLanes();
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
  el("countWord").textContent = tracks.length === 1 ? "track" : "tracks";
  slider.value = String(cursor);
  const at = el("time").textContent = frame.time.toFixed(2) + " s";
  const total = state.recorded ? history.frames.at(-1)!.time.toFixed(2) + " s" : "";
  el("total").textContent = total && "/ " + total;
  slider.setAttribute("aria-valuetext", at + (total && " of " + total));
  const t = tracks.find((t) => t.id === state.selected);
  pick.disabled = !tracks.length;
  button("export").disabled = !t;
  for (const section of document.querySelectorAll<HTMLElement>(".needs-track"))
    section.hidden = !t;
  const i = t ? tracks.indexOf(t) : -1,
    actual = frame.truth?.[i];
  const matched = frame.truth?.filter(Boolean).length ?? 0;
  el("compare").hidden = !frame.pair && !frame.sigma;
  el("truthNumbers").hidden = !frame.scene && !matched;
  el("filters").hidden = !frame.pair && !frame.sigma;
  el("filterTitle").textContent = frame.pair ? "SELECT TRACKER" : "3D ERROR · SELECT FILTER";
  el("summary").hidden = !frame.pair;
  el("delta").hidden = !!frame.pair;
  for (const id of ["anees", "bounds"]) el(id).hidden = !!frame.pair || !matched;
  el("scene").hidden = !!frame.pair || !frame.scene;
  if (frame.scene && !frame.pair) {
    const { gospa, missed, false: wrong, switches } = frame.scene;
    const { gospa: setup } = state.recorded ? state.fileMetadata : state.liveMetadata;
    const cutoff = (setup as { cutoff_m?: unknown } | undefined)?.cutoff_m;
    el("scene").textContent = "GOSPA " + gospa.toFixed(1) + " m" +
      (typeof cutoff === "number" ? " (cut-off " + Number(cutoff.toPrecision(4)) + " m)" : "") + "  ·  " + missed + " MISSED  ·  " +
      wrong + " FALSE  ·  " + switches + (switches === 1 ? " ID SWITCH" : " ID SWITCHES");
  }
  if (frame.pair) trackerSummary(frame.pair);
  else if (frame.sigma && !actual) {
    button("ekf").textContent = "EKF";
    button("ukf").textContent = "UKF";
  }
  el("nees").hidden = !actual;
  button("truth").disabled = !actual;
  const detections = button("detections");
  detections.hidden = !frame.detections;
  if (frame.detections) {
    const text = "Detections: " + detectionSummary(frame, Number(state.ukf && !!frame.pair));
    detections.title = text;
    detections.setAttribute("aria-label", text);
  }
  button("save").disabled = false;
  button("report").disabled = false;
  if (!t) {
    pick.selectedIndex = -1;
    el("state").textContent = tracks.length ? "Selected track absent" : "No tracks";
    el("motion").textContent = "";
    showVerdict({ tone: "idle", title: tracks.length ? "Selected track absent" : "No tracks", words: "" }, "");
    showFixResult();
    renderTrackTable(frame);
    return;
  }
  if (matched) {
    const format = (x: number) => Number.isFinite(x) ? x.toFixed(2) : "\u2014";
    const stats = ensemble(tracks,frame.truth);
    const average = (rows: typeof tracks) => format(ensemble(rows,frame.truth).mean);
    el("nees").textContent = "NEES " + format(t.nees) + " (95% " + band(t).map(format).join("-") + ")" +
      (t.legacy ? " illustrative 6D" : t.jitter ? " regularised" : t.stateDim!==t.truthDim ? " dimension mismatch" : "");
    el("anees").textContent = frame.sigma
      ? "ANEES  EKF " + average(frame.ekf) + " / UKF " + average(frame.sigma)
      : "ANEES " + average(tracks);
    el("bounds").textContent =
      "95% " + stats.count + (frame.sigma ? (stats.count === 1 ? " TRACK  " : " TRACKS  ") : " MATCHED  ") +
      stats.bounds.map(format).join("-");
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
  let trailOldest = frame.time;
  for (let i = cursor, age = 0; i >= 0 && age < 240; i--, age++) {
    const f = history.frames[i];
    if (f.seq + age !== frame.seq || !f.tracks.some((row) => row.id === t.id)) break;
    trailOldest = f.time;
  }
  const trailSpan = Math.max(0, frame.time - trailOldest);
  const lost = lostFramesBefore(history.frames, cursor);
  const trailNote = state.trails && trailSpan > 0
    ? "   ·   Trail " + (trailSpan < 4.9 ? Number(trailSpan.toFixed(2)) : Math.round(trailSpan)) + " s"
    : "";
  const gapNote = lost ? "   ·   " + lost + (lost === 1 ? " lost frame" : " lost frames") : "";
  el("motion").textContent =
    nameOf(t.id) +
    "   ·   " +
    Math.hypot(t.mean[1], t.mean[3], t.mean[5]).toFixed(1) +
    " m/s   ·   Dashed line = 3 s projection" +
    trailNote +
    gapNote;
  pick.value = String(state.selected);
  const { text: score, isAlert } = describeAlert(t.flags);
  el("state").textContent =
    (frame.pair ? pairName(state.ukf ? 1 : 0) || "Tracker " + (state.ukf ? "B" : "A") : filterName(t.type, (state.recorded ? state.fileMetadata : state.liveMetadata).filter_labels)) +
    " \u00b7 " + score.replace(/^[\u25cf\u25cb\u25cc]\s*/, "").replace(/(Over|Within) limit/, (m) => "ANIS " + m.toLowerCase());
  el("state").classList.toggle("warn", isAlert);
  const judged = verdict(t, !!actual);
  const [low, high] = band(t);
  if (actual && !(t.flags & 2) && (t.nees < low || t.nees > high))
    judged.words += `\nNEES is ${t.nees.toFixed(1)}. ${low.toFixed(1)} to ${high.toFixed(1)} is normal.`;
  if (t.flags & 1) {
    // A 95% test on many tracks always has a few alerts. Say how many are normal.
    const scored = tracks.filter((row) => !(row.flags & 6)).length;
    if (scored > 1) judged.words += "\n" + tracks.filter((row) => row.flags & 1).length + " of " + scored +
      " tracks alert now. With a correct filter, about " + (0.05 * scored).toFixed(1) + " would.";
  }
  showVerdict(judged, surpriseBar(t) + (actual ? claimBars(t, actual) : ""));
  showFixResult(t);
  document.querySelector("#meanState tbody")!.innerHTML = ["E", "N", "U"]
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
  const dash = (x: number) => (Number.isFinite(x) ? x.toFixed(2) : "\u2014");
  const metric = (label: string, x: number, y: number) => {
    const over = Number.isFinite(x) && Number.isFinite(y) && x > y;
    return (
      "<div><span>" +
      label +
      '</span><span class="' +
      (over ? "warn" : "") +
      '">' +
      (over ? "⚠ " : "") +
      dash(x) +
      " / " +
      dash(y) +
      "</span></div>"
    );
  };
  el("metrics").style.filter = t.flags & 2 ? "grayscale(1) opacity(.55)" : "";
  el("metrics").innerHTML =
    metric("NIS", t.nis, nisBound(t.dof)) + metric("ANIS", t.avg, t.limit);
  drawPlot(frame);
  renderTrackTable(frame);
}

let tableSortKey: TrackSortKey = "id";
let tableSortDir: SortDir = "asc";
const tableRows = new Map<number, HTMLTableRowElement>();

function updateSortHeaders() {
  for (const th of document.querySelectorAll<HTMLTableCellElement>("#trackTable thead th")) {
    const btn = th.querySelector<HTMLButtonElement>("button[data-sort]");
    if (!btn) continue;
    th.setAttribute(
      "aria-sort",
      btn.dataset.sort === tableSortKey
        ? tableSortDir === "asc"
          ? "ascending"
          : "descending"
        : "none",
    );
  }
}

function renderTrackTable(frame: Frame) {
  const tbody = el("trackTableBody");
  const active = document.activeElement;
  const focusedTr =
    active instanceof HTMLElement && tbody.contains(active) ? active.closest("tr") : null;
  const focusedId = focusedTr?.dataset.trackId ? Number(focusedTr.dataset.trackId) : null;

  const sorted = sortTrackRows(
    buildTrackRows(frame.tracks, frame.truth, nameOf),
    tableSortKey,
    tableSortDir,
  );
  const seen = new Set<number>();

  sorted.forEach((row, idx) => {
    seen.add(row.id);
    let tr = tableRows.get(row.id);
    if (!tr) {
      tr = document.createElement("tr");
      tr.dataset.trackId = String(row.id);
      const idCell = document.createElement("td");
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "track-select";
      btn.onclick = (e) => {
        e.stopPropagation();
        state.selected = row.id;
        state.revision++;
        const cur = history.frames[history.cursor];
        if (cur) inspect(cur);
      };
      idCell.appendChild(btn);
      tr.appendChild(idCell);
      for (let c = 0; c < 5; c++) tr.appendChild(document.createElement("td"));
      tr.onclick = () => {
        state.selected = row.id;
        state.revision++;
        const cur = history.frames[history.cursor];
        if (cur) inspect(cur);
      };
      tableRows.set(row.id, tr);
    }
    const selected = row.id === state.selected;
    tr.classList.toggle("selected", selected);
    const cells = tr.children;
    const btn = cells[0].firstElementChild as HTMLButtonElement;
    const idText = String(row.id);
    if (btn.textContent !== idText) btn.textContent = idText;
    const ariaLabel = `${row.id} \u2014 select track ${row.label}`;
    if (btn.getAttribute("aria-label") !== ariaLabel) btn.setAttribute("aria-label", ariaLabel);
    if (btn.ariaPressed !== String(selected)) btn.ariaPressed = String(selected);
    const values = [
      row.label,
      formatScore(row.nis),
      formatScore(row.anis),
      formatScore(row.nees),
      row.alertText,
    ];
    for (let c = 0; c < values.length; c++) {
      const cell = cells[c + 1];
      if (cell.textContent !== values[c]) cell.textContent = values[c];
    }
    cells[5].classList.toggle("warn", row.isAlert);

    const existingAtIdx = tbody.children[idx];
    if (existingAtIdx !== tr) {
      tbody.insertBefore(tr, existingAtIdx ?? null);
    }
  });

  for (const [id, tr] of tableRows) {
    if (!seen.has(id)) {
      tr.remove();
      tableRows.delete(id);
    }
  }

  if (focusedId !== null) {
    const keepTr = tableRows.get(focusedId);
    const keepBtn = keepTr?.querySelector<HTMLButtonElement>(".track-select");
    if (keepBtn && document.activeElement !== keepBtn) {
      keepBtn.focus({ preventScroll: true });
    }
  }
}

const modes = [...document.querySelectorAll<HTMLButtonElement>("#modes button")];
let mode = "ANIS";

function drawPlot(frame: Frame) {
  const { frames, cursor } = history;
  type Track = Frame["tracks"][number];
  const samples: { track: Track; truth?: Float32Array; other?: Track }[] = [];
  for (let age = 0; age <= Math.min(99, cursor); age++) {
    const f = frames[cursor - age];
    const i = f.tracks.findIndex(t => t.id === state.selected);
    if (i < 0 || f.seq + age !== frame.seq) break;
    samples.push({
      track: f.tracks[i], truth: f.truth?.[i],
      other: f.sigma && (state.ukf ? f.ekf : f.sigma)[i],
    });
  }
  samples.reverse();
  // Scene metrics do not depend on the selected track: walk back over contiguous frames.
  const scenes: Frame[] = [];
  for (let age = 0; age <= Math.min(99, cursor); age++) {
    const f = frames[cursor - age];
    if (f.seq + age !== frame.seq) break;
    scenes.push(f);
  }
  scenes.reverse();
  const matched = samples.some(s => s.truth);
  const scened = scenes.some(f => f.scene);
  if ((!matched && (mode === "NEES" || mode === "Error")) || (!scened && mode === "GOSPA")) mode = "ANIS";
  for (const option of modes) {
    const name = option.textContent;
    option.disabled = name === "GOSPA" ? !scened : !matched && name !== "ANIS";
    option.ariaPressed = String(name === mode);
  }
  const gospa = mode === "GOSPA";
  const other = Number(!state.ukf);
  const series = (key: "track" | "other") => gospa ? scenes.map(f => {
    const scene = key === "track" ? f.scene : f.pair?.[other].scene;
    return scene ? scene.gospa : NaN;
  }) : samples.map(s => {
    const t = s[key];
    if (!t) return NaN;
    if (mode === "ANIS") return t.flags & 2 ? NaN : t.avg;
    if (mode === "NEES") return t.nees;
    const p = s.truth;
    return p ? Math.hypot(t.mean[0]-p[0], t.mean[2]-p[2], t.mean[4]-p[4]) : NaN;
  });
  const primary = series("track"), secondary = frame.sigma || (gospa && frame.pair) ? series("other") : [];
  const limits = mode === "ANIS" ? samples.map(s => s.track.limit) : [];
  const bands = mode === "NEES" ? samples.map((s) => band(s.track)) : [];
  const maximum = Math.max(mode === "ANIS" ? 6 : 0.001, ...bands.map(([, hi]) => hi).filter(Number.isFinite),
    ...limits.filter(Number.isFinite), ...primary.filter(Number.isFinite), ...secondary.filter(Number.isFinite));
  const count = primary.length;
  // The whole width is the time that has been recorded, with room for the marks at both ends.
  const x = (i: number) => count > 1 ? 5 + 210 * i / (count - 1) : 110;
  const y = (value: number) => 64 - 58 * value / maximum;
  function path(values: number[], style: string) {
    let d = "", start = true;
    values.forEach((value, i) => {
      if (!Number.isFinite(value)) { start = true; return; }
      d += (start ? "M" : "L") + x(i).toFixed(1) + "," + y(value).toFixed(1);
      if (start) d += "h0";
      start = false;
    });
    return d ? `<path d="${d}" fill="none" stroke-width="1.6" stroke-linecap="round" ${style}/>` : "";
  }
  const accent = "var(--a)";
  const alertStroke = "var(--warn)";
  const otherStroke = "var(--fg-strong)";
  // Non-colour diamond cue at the highest plotted point.
  let peakIndex = -1, peakVal = -Infinity;
  primary.forEach((v, idx) => {
    if (Number.isFinite(v) && v > peakVal) {
      peakVal = v;
      peakIndex = idx;
    }
  });
  const peakMarker = peakIndex >= 0
    ? (() => {
        const px = x(peakIndex);
        const py = y(peakVal);
        const over = mode === "ANIS" && Number.isFinite(limits[peakIndex]) && peakVal > limits[peakIndex];
        return `<polygon points="${px},${py - 4} ${px + 4},${py} ${px},${py + 4} ${px - 4},${py}" fill="${over ? alertStroke : accent}" stroke="var(--surface)" stroke-width="0.8"/>`;
      })()
    : "";
  const width = 210 / Math.max(1, count - 1);
  const limit = limits.at(-1) ?? NaN;
  const reference = mode === "NEES"
    ? bands.map(([lo, hi], i) => Number.isFinite(hi)
        ? `<rect x="${x(i) - width / 2}" width="${width}" y="${y(hi)}" height="${y(lo) - y(hi)}" fill="${accent}" opacity=".2"/>` : "").join("")
    : (count > 1 ? path(limits, `stroke="${alertStroke}" stroke-dasharray="4 4"`) : "") + (count > 1 && Number.isFinite(limit)
        ? `<text x="215" y="${y(limit) - 3}" text-anchor="end" fill="${alertStroke}">limit ${limit.toFixed(1)}</text>` : "");
  el("plot").innerHTML = reference + path(secondary, `stroke="${otherStroke}" stroke-dasharray="2 3" opacity=".7"`) +
    path(primary, `stroke="${accent}"`) + peakMarker;
  const unit = gospa || mode === "Error" ? " m" : "";
  const from = count ? frames[cursor - count + 1].time : frame.time;
  const span = Math.max(0, frame.time - from);
  const seconds = span < 4.9 ? Number(span.toFixed(2)) : Math.round(span);
  const lost = lostFramesBefore(frames, cursor);
  const latest = primary.at(-1) ?? NaN;
  el("plotKey").textContent = mode + (Number.isFinite(latest) ? ` ${latest.toFixed(1)}${unit} now · peak ${peakVal.toFixed(1)}${unit}` : " has no score now") +
    (lost ? ` · ${lost} lost` : "") +
    (frame.sigma ? (state.ukf ? " · EKF dotted" : " · UKF dotted") : gospa && frame.pair ? (state.ukf ? " · A dotted" : " · B dotted") : "");
  el("plotSpan").textContent = count > 1 ? from.toFixed(2) + " s" : "One scan so far. Play on to see a trend.";
  el("plotEnd").textContent = count > 1 ? frame.time.toFixed(2) + " s" : "";
  el("plotHelp").textContent = PLOT_HELP[mode as PlotMode];
  el("plotSummary").textContent = summarizePlot({
    mode: mode as PlotMode,
    values: primary,
    limits,
    band: bands.at(-1),
    spanSeconds: seconds,
    lostFrames: lost,
  });
}
export function initInspector() {
  button("ukf").onclick = () => choose(true);
  button("ekf").onclick = () => choose(false);
  button("report").onclick = () => {
    const a = document.createElement("a");
    const html = report(history.frames, state.recorded ? state.fileMetadata : state.liveMetadata);
    a.href = URL.createObjectURL(new Blob([html], {type:"text/html"}));
    a.download = "tracking-report.html";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  };
  button("export").onclick = () => {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(
      new Blob([csv(history.frames, state.selected)], { type: "text/csv" }),
    );
    a.download = nameOf(state.selected).replace(/[\\/:*?"<>|]/g, "_") + ".csv";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  };
  button("labels").onclick = () => {
    state.labelChoice = button("labels").ariaPressed !== "true";
    state.revision++;
  };
  pick.onchange = () => (state.selected = +pick.value);
  for (const option of modes) option.onclick = () => {
    if (mode === option.textContent) return;
    mode = option.textContent!;
    drawPlot(history.frames[history.cursor]);
  };
  for (const btn of document.querySelectorAll<HTMLButtonElement>("#trackTable thead button[data-sort]")) {
    btn.onclick = () => {
      const key = btn.dataset.sort as TrackSortKey;
      const next = nextSort(tableSortKey, tableSortDir, key);
      tableSortKey = next.key;
      tableSortDir = next.dir;
      updateSortHeaders();
      const cur = history.frames[history.cursor];
      if (cur) renderTrackTable(cur);
    };
  }
  updateSortHeaders();
  // The open or closed numbers are remembered. A link or a live tracker opens them, a first visit does not.
  const numbers = el("numbers") as HTMLDetailsElement;
  numbers.querySelector("summary")!.onclick = () => remember("numbers", numbers.open ? "closed" : "open");
  // On a narrow screen the file and connect buttons move from the header into the drawer.
  const narrow = matchMedia("(max-width: 700px), (max-height: 500px)");
  const drawer = el("inspector");
  const drawerBtn = button("drawerBtn");
  const closeDrawer = button("closeDrawer");
  const setDrawer = (open: boolean, moveFocus = true) => {
    drawer.classList.toggle("open", open);
    drawerBtn.ariaExpanded = String(open);
    // The sheet covers the page, so the keyboard stays on the sheet too.
    for (const part of document.querySelectorAll<HTMLElement>("header, main, footer")) part.inert = open;
    if (moveFocus) (open ? closeDrawer : drawerBtn).focus();
  };
  drawerBtn.onclick = el("verdictBar").onclick = () => setDrawer(!drawer.classList.contains("open"));
  closeDrawer.onclick = () => setDrawer(false);
  document.addEventListener("click", (e) => {
    if (e.target === document.body || e.target === document.documentElement)
      if (drawer.classList.contains("open")) setDrawer(false);
  });
  const place = () => {
    setDrawer(false, false);
    el(narrow.matches ? "fileActions" : "files").append(button("connect"), button("open"), button("save"));
  };
  narrow.addEventListener("change", place);
  place();
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && drawer.classList.contains("open") && !document.querySelector(".def:popover-open")) {
      e.preventDefault();
      setDrawer(false);
    }
  });
}
