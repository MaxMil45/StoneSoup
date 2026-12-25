// Optional try_fix() result from session metadata. Parsing and formatting only; callers render as text.
import { clean } from "./text.ts";

export type FixTone = "explains" | "hides" | "unsure";
export type FixScore = { alerts: number | null; nis: number | null; verdict: string };
export type FixChange = {
  kind: string;
  unit: string;
  size: (number | null)[];
  low: (number | null)[];
  high: (number | null)[];
  start: number | null;
  problem: string;
  // How often such a range should hold the true size: null for a rough one, undefined in a session from before it was sent.
  level: number | null | undefined;
  note: string;
};
export type FixResult = {
  cause: string | null;
  verdict: string;
  tone: FixTone;
  reason: string;
  run: string;
  sensor: string | null;
  scans: [number, number] | null;
  change: FixChange | null;
  before: FixScore | null;
  after: FixScore | null;
};

const FACTORS = new Set(["process", "measurement", "everything"]);
const UNITS = new Set(["x", "deg", "m", "s"]);
const KIND_UNIT: Record<string, string> = { bearing: "deg", clock: "s", range: "m", shift: "m" };
const TONES: Record<string, FixTone> = {
  "this fix explains it": "explains",
  "it only hides it": "hides",
  "can't tell": "unsure",
};

const record = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);
const finite = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);
const text = (v: unknown, max: number) => (typeof v === "string" ? clean(v, max) : "");
const int = (v: unknown): number | null =>
  typeof v === "number" && Number.isInteger(v) && v >= 0 ? v : null;

export const isNoiseFactor = (kind: string) => FACTORS.has(kind);

function numList(raw: unknown) {
  if (!Array.isArray(raw)) return [];
  return raw.slice(0, 2).map(finite);
}

function parseScore(raw: unknown): FixScore | null {
  if (!record(raw)) return null;
  const a = finite(raw.alerts);
  const n = finite(raw.nis);
  return {
    alerts: a !== null && a >= 0 && a <= 1 ? a : null,
    nis: n !== null && n >= 0 ? n : null,
    verdict: text(raw.verdict, 32),
  };
}

function parseChange(raw: unknown): FixChange | null {
  if (!record(raw)) return null;
  const kind = text(raw.kind, 24);
  const rawUnit = text(raw.unit, 8);
  const level = finite(raw.level);
  const unit = UNITS.has(rawUnit) ? rawUnit : FACTORS.has(kind) ? "x" : (KIND_UNIT[kind] ?? "");
  return {
    kind,
    unit,
    size: numList(raw.size),
    low: numList(raw.low),
    high: numList(raw.high),
    start: int(raw.start),
    problem: text(raw.problem, 200),
    level: raw.level === undefined ? undefined : level !== null && level > 0 && level < 1 ? level : null,
    note: text(raw.note, 400),
  };
}

export function parseFix(raw: unknown, sessionId?: unknown): FixResult | undefined {
  if (!record(raw)) return;
  if (raw.session_id !== undefined && raw.session_id !== null) {
    if (typeof raw.session_id !== "string") return;
    if (typeof sessionId === "string" && raw.session_id !== sessionId) return;
  }
  const hasAny = ["verdict", "cause", "reason", "change", "before", "after"].some((k) => raw[k] !== undefined);
  if (!hasAny) return;
  const rawVerdict = text(raw.verdict, 32);
  const tone = TONES[rawVerdict];
  const rawCause = text(raw.cause, 24);
  const rawSensor = typeof raw.sensor === "string"
    ? clean(raw.sensor, 32)
    : typeof raw.sensor === "number" && Number.isInteger(raw.sensor)
      ? String(raw.sensor)
      : "";
  const scansRaw = Array.isArray(raw.scans) && raw.scans.length === 2 ? raw.scans.map(int) : null;
  const scans: [number, number] | null =
    scansRaw && scansRaw[0] !== null && scansRaw[1] !== null && scansRaw[0] <= scansRaw[1]
      ? [scansRaw[0], scansRaw[1]]
      : null;
  return {
    cause: rawCause || null,
    verdict: tone ? rawVerdict : "unknown",
    tone: tone ?? "unsure",
    reason: text(raw.reason, 400),
    run: text(raw.run, 64),
    sensor: rawSensor || null,
    scans,
    change: parseChange(raw.change),
    before: parseScore(raw.before),
    after: parseScore(raw.after),
  };
}

function sig(v: number, signed = false) {
  const n = Number(v.toPrecision(3)) || 0;
  return (signed && n > 0 ? "+" : "") + String(n);
}

export function formatFixSize(change: FixChange | null) {
  if (!change) return "none";
  if (change.problem) return change.problem;
  if (!change.size.length) return "unknown";
  const factor = isNoiseFactor(change.kind);
  const unit = change.unit ? " " + change.unit : "";
  let hasNum = false;
  const parts = change.size.map((v, i) => {
    const lo = change.low[i] ?? null;
    const hi = change.high[i] ?? null;
    if (v !== null || lo !== null || hi !== null) hasNum = true;
    else return "unknown";
    const fmt = (x: number | null) => (x === null ? "unknown" : sig(x, !factor));
    const head = v === null ? "unknown" : factor ? "x" + sig(v) : sig(v, true) + unit;
    if (factor && (lo === null || hi === null)) return `${head} (range unavailable)`;
    const kind = !factor ? "95%" : change.level ? `about ${Math.round(change.level * 100)}%` : "rough range";
    return `${head} (${kind} ${fmt(lo)} to ${fmt(hi)})`;
  });
  const text = parts.length === 2 ? `east ${parts[0]}, north ${parts[1]}` : parts[0];
  return !factor && hasNum && change.start !== null ? `${text} from scan ${change.start}` : text;
}

// What the range of a noise factor rests on, in the words of the run, or "" when there is nothing to add.
export function fixRangeNote(change: FixChange | null) {
  if (!change || change.problem || !change.size.length || !isNoiseFactor(change.kind)) return "";
  if (change.level === undefined)
    return "This session was saved by an older version. Its range for the noise factor is too narrow " +
      "(in simulated runs it held the true factor 83% of the time for measurement noise, 75% for process noise).";
  return change.note || (change.level ? "" : "The range of this noise factor is rough and probably too narrow.");
}

export function formatFixAlerts(score: FixScore | null, missing = "unknown") {
  if (!score) return missing;
  return score.alerts === null ? "unknown" : (score.alerts * 100).toFixed(1) + "%";
}

export function formatFixNis(score: FixScore | null, missing = "unknown") {
  if (!score) return missing;
  return score.nis === null ? "unknown" : score.nis.toFixed(2) + (score.verdict ? " " + score.verdict : "");
}
