import { ensemble } from "./consistency.ts";
import type { Frame } from "./history.ts";
import type { Metadata } from "./frame.ts";

const fmt = (v: number | undefined) =>
  v !== undefined && Number.isFinite(v) ? v.toFixed(2) : "missing";
const escape = (v: unknown) =>
  String(v)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;");
function table(head: string, rows: string[][]) {
  return (
    "<table><thead><tr>" +
    head
      .split("|")
      .map((t) => "<th>" + t + "</th>")
      .join("") +
    "</tr></thead><tbody>" +
    rows
      .map(
        (row) =>
          "<tr>" +
          row.map((cell) => "<td>" + escape(cell) + "</td>").join("") +
          "</tr>",
      )
      .join("") +
    "</tbody></table>"
  );
}
function plot(name: string, series: number[][]) {
  let max = 1;
  for (const line of series)
    for (const x of line) if (Number.isFinite(x)) max = Math.max(max, x);
  return (
    "<h3>" +
    name +
    " - 0 to " +
    fmt(max) +
    '</h3><svg role="img" aria-label="' +
    name +
    ' by scan" viewBox="0 0 800 110">' +
    series
      .map((line, j) => {
        let path = "",
          start = true;
        line.forEach((v, i) => {
          if (!Number.isFinite(v)) {
            start = true;
            return;
          }
          path +=
            (start ? "M" : "L") +
            (2 + (i * 796) / Math.max(1, line.length - 1)).toFixed(2) +
            " " +
            (105 - (100 * v) / max).toFixed(2) +
            (start ? "h0" : "");
          start = false;
        });
        return (
          '<path d="' +
          path +
          '" fill="none" stroke="' +
          (j ? "#ac5110" : "#006860") +
          '" stroke-linecap="round" stroke-width="2"/>'
        );
      })
      .join("") +
    "</svg>"
  );
}

export function report(frames: Frame[], meta: Metadata) {
  let html =
    '<!doctype html><html lang="en"><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'"><title>Tracking report</title><style>body{font:16px system-ui;color:#14334a;margin:auto;padding:2rem;max-width:75rem}table{border-collapse:collapse;font-variant-numeric:tabular-nums}td,th{padding:.45rem;border-bottom:1px solid #ccd;text-align:right}th,svg{background:#eef5f5}svg{width:100%}h2{border-top:3px solid teal;padding-top:1rem}</style><h1>Tracking report</h1><p>' +
    escape(meta.scenario ?? "Unknown source") +
    " - " +
    frames.length +
    (frames.length === 1 ? " scan" : " scans") +
    "</p><p>Plots follow scan order. Orange lines show reference bounds. Legacy NEES assumes six dimensions. Gates can bias the sample. Regularised scores are approximate.</p>";
  const groups = new Map<
    string,
    {
      rows: Frame["tracks"];
      truth: Frame["truth"];
      scene: Frame["scene"];
      frame: Frame;
      index: number;
    }[]
  >();
  frames.forEach((f, index) => {
    const sides =
      f.pair ??
      (f.sigma
        ? [
            { ...f, tracks: f.ekf },
            { ...f, tracks: f.sigma },
          ]
        : [f]);
    sides.forEach((s, i) => {
      const key = f.pair
        ? "Tracker " + "AB"[i]
        : f.sigma
          ? ["EKF", "UKF"][i]
          : "Single";
      if (!groups.has(key)) groups.set(key, []);
      groups
        .get(key)!
        .push({
          rows: s.tracks,
          truth: s.truth,
          scene: s.scene,
          frame: f,
          index,
        });
    });
  });
  for (const [key, group] of groups) {
    const tracks = new Map<
      number,
      { seen: number; coast: number; alerts: number; jitter: number }
    >();
    const means: number[] = [],
      lo: number[] = [],
      hi: number[] = [],
      anis: number[] = [],
      limits: number[] = [];
    const alerts: string[][] = [];
    const scans = group.map(({ rows, truth, scene, frame, index }) => {
      const stats = ensemble(rows, truth);
      means.push(stats.mean);
      lo.push(stats.bounds[0]);
      hi.push(stats.bounds[1]);
      let n = 0,
        sum = 0,
        limit = 0;
      for (const t of rows) {
        const a = tracks.get(t.id) ?? {
          seen: 0,
          coast: 0,
          alerts: 0,
          jitter: 0,
        };
        tracks.set(t.id, a);
        a.seen++;
        if (t.jitter) a.jitter++;
        if (t.flags & 2) a.coast++;
        else if (Number.isFinite(t.avg)) {
          sum += t.avg;
          limit += t.limit;
          n++;
        }
        if (t.flags & 1) {
          a.alerts++;
          alerts.push([String(index), String(t.id), fmt(t.avg), fmt(t.limit)]);
        }
      }
      anis.push(sum / n);
      limits.push(limit / n);
      return [
        String(index),
        fmt(frame.time),
        String(rows.length),
        String(stats.count),
        fmt(stats.mean),
        ...stats.bounds.map(fmt),
        fmt(scene?.gospa),
        fmt(scene?.localisation),
        ...[scene?.missed, scene?.false, scene?.switches].map((x) =>
          String(x ?? "missing"),
        ),
      ];
    });
    const labels = meta[key === "Tracker B" ? "compare_labels" : "labels"] as
      Record<string, unknown> | undefined;
    html +=
      "<h2>" +
      key +
      "</h2>" +
      plot("ANEES and 95% bounds", [means, lo, hi]) +
      plot("Mean ANIS and mean row limit", [anis, limits]) +
      "<h3>Tracks</h3>" +
      table(
        "ID|Label|Scans|Coasts|Alert scans|Regularised",
        Array.from(tracks, ([id, t]) => [
          String(id),
          String(labels?.[id] ?? "missing"),
          ...Object.values(t).map(String),
        ]),
      ) +
      "<h3>Alerts</h3>" +
      (alerts.length ? table("Index|ID|ANIS|Limit", alerts) : "None") +
      "<h3>Scene by scan</h3>" +
      table(
        "Index|Seconds|Tracks|Scored matches|ANEES|Low|High|GOSPA|Localisation|Missed|False|Switches",
        scans,
      );
  }
  return html + "</html>";
}
