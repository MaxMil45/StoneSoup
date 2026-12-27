export interface TrackTableInput {
  id: number;
  flags: number;
  nis: number;
  avg: number;
  nees: number;
}

export type TrackSortKey = "id" | "label" | "nis" | "anis" | "nees" | "alert";
export type SortDir = "asc" | "desc";

export interface TrackTableRow {
  id: number;
  label: string;
  nis: number;
  anis: number;
  nees: number;
  alertRank: number;
  alertText: string;
  isAlert: boolean;
}

export function describeAlert(flags: number): { rank: number; text: string; isAlert: boolean } {
  if (flags & 2) return { rank: 2, text: "\u25cc Coasting", isAlert: false };
  if (flags & 4) return { rank: 1, text: "\u25cb No score", isAlert: false };
  if (flags & 1) return { rank: 3, text: "\u26a0 Over limit", isAlert: true };
  return { rank: 0, text: "\u25cf Within limit", isAlert: false };
}

export function buildTrackRows(
  tracks: readonly TrackTableInput[],
  truth: readonly (Float32Array | undefined)[] | undefined,
  labelOf: (id: number) => string,
): TrackTableRow[] {
  return tracks.map((t, i) => {
    const alert = describeAlert(t.flags);
    const unscored = Boolean(t.flags & 4);
    return {
      id: t.id,
      label: labelOf(t.id),
      nis: unscored ? NaN : t.nis,
      anis: unscored ? NaN : t.avg,
      nees: truth?.[i] ? t.nees : NaN,
      alertRank: alert.rank,
      alertText: alert.text,
      isAlert: alert.isAlert,
    };
  });
}

function compareFinite(a: number, b: number, dir: SortDir): number {
  const fa = Number.isFinite(a);
  const fb = Number.isFinite(b);
  if (fa !== fb) return fa ? -1 : 1; // Always push NaN / unavailable values to the bottom.
  if (!fa) return 0;
  return dir === "asc" ? a - b : b - a;
}

export function sortTrackRows(
  rows: readonly TrackTableRow[],
  key: TrackSortKey,
  dir: SortDir,
): TrackTableRow[] {
  const sign = dir === "asc" ? 1 : -1;
  return [...rows].sort((a, b) => {
    let cmp: number;
    if (key === "id") cmp = (a.id - b.id) * sign;
    else if (key === "label")
      cmp = a.label.localeCompare(b.label, undefined, { numeric: true, sensitivity: "base" }) * sign;
    else if (key === "nis") cmp = compareFinite(a.nis, b.nis, dir);
    else if (key === "anis") cmp = compareFinite(a.anis, b.anis, dir);
    else if (key === "nees") cmp = compareFinite(a.nees, b.nees, dir);
    else {
      cmp = (a.alertRank - b.alertRank) * sign;
      if (cmp === 0) cmp = compareFinite(a.anis, b.anis, "desc");
    }
    return cmp !== 0 ? cmp : a.id - b.id;
  });
}

export function nextSort(
  currentKey: TrackSortKey,
  currentDir: SortDir,
  clickedKey: TrackSortKey,
): { key: TrackSortKey; dir: SortDir } {
  if (currentKey === clickedKey) {
    return { key: clickedKey, dir: currentDir === "asc" ? "desc" : "asc" };
  }
  const defaultDir: SortDir = clickedKey === "id" || clickedKey === "label" ? "asc" : "desc";
  return { key: clickedKey, dir: defaultDir };
}

export function formatScore(value: number): string {
  return Number.isFinite(value) ? value.toFixed(2) : "\u2014";
}
