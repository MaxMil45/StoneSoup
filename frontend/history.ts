import type { decode, Metadata } from "./frame.ts";
export type Frame = ReturnType<typeof decode>;

// Allow for decoded JS arrays and objects as well as the wire payload.
// A detached paused window can coexist with the live window.
const budget = 128 * 1024 * 1024;
const cost = (f: Frame) =>
  f.raw.byteLength + 512 + (f.ekf.length + (f.pair?.[1].tracks.length ?? f.sigma?.length ?? 0)) * 1024;

// Preserve a bounded review window when the live ring starts evicting frames.
export class HistoryBuffer {
  live: Frame[] = [];
  frames = this.live;
  cursor = 0;
  playing = true;
  private bytes = 0;
  capacity = 1600;
  get atLive() {
    return (
      this.frames === this.live &&
      this.playing &&
      this.cursor === this.live.length - 1
    );
  }
  push(frame: Frame) {
    const follow =
      this.atLive ||
      (this.frames === this.live && !this.live.length && this.playing);
    this.bytes += cost(frame);
    while (this.live.length && (this.live.length >= this.capacity || this.bytes > budget)) {
      if (!follow && this.frames === this.live) this.frames = this.live.slice();
      this.bytes -= cost(this.live.shift()!);
    }
    this.live.push(frame);
    if (follow) this.cursor = this.live.length - 1;
  }
  // Forget the frames before `first`, or all of them: a new run took over the connection.
  restart(first?: Frame) {
    const attached = this.frames === this.live;
    const at = first ? Math.max(0, this.live.indexOf(first)) : this.live.length;
    for (const frame of this.live.splice(0, at)) this.bytes -= cost(frame);
    if (attached) this.resumeLive();
  }
  seek(index: number) {
    this.playing = false;
    this.cursor = Math.max(0, Math.min(index, this.frames.length - 1));
  }
  resumeLive() {
    this.frames = this.live;
    this.cursor = Math.max(0, this.frames.length - 1);
    this.playing = true;
  }
}

// True when a live run has ended and its last scan is here. A late viewer gets the scans after the metadata.
export function runOver(live: Frame[], metadata: Metadata) {
  const last = live.at(-1);
  return metadata.status === "finished" && !!last && !(Number(metadata.tick) > last.seq);
}

// A contiguous run above the bound forms one event. Keep the highest ANIS.
export function review(frames: Frame[], id: number) {
  const peaks: number[] = [];
  let high = false,
    max = -Infinity;
  const samples = frames.map((frame, i) => {
    const t = frame.tracks.find((v) => v.id === id);
    if (!i || frame.seq !== frames[i - 1].seq + 1) high = false;
    if (t && t.flags & 1) {
      if (!high) {
        peaks.push(i);
        max = t.avg;
      } else if (t.avg > max) {
        peaks[peaks.length - 1] = i;
        max = t.avg;
      }
      high = true;
    } else high = false;
    return t;
  });
  return { samples, peaks };
}

// Nine significant digits suffice for a binary32 round trip.
function decimal(value: number) {
  if (Number.isNaN(value)) return "";
  const f = Math.fround(value);
  if (Object.is(f, -0)) return "-0";
  for (let digits = 1; digits <= 9; digits++) {
    const candidate = Number(f.toPrecision(digits));
    if (Math.fround(candidate) === f) return String(candidate);
  }
  return String(f);
}

function sceneColumns(scene: Frame["scene"]) {
  if (!scene) return ["", "", "", ""];
  return [scene.gospa, scene.missed, scene.false, scene.switches].map(decimal);
}

export function csv(frames: Frame[], id: number) {
  const independent = frames.some((f) => f.pair);
  // Scene metrics belong to the frame, so each row repeats its frame's values.
  const scened = frames.some((f) => f.scene);
  const header =
    "sequence,time_s,track_id,east_m,ve_mps,north_m,vn_mps,up_m,vu_mps,nis,anis,anis_upper,alert," +
    (independent ? "nees" : "nees_ekf,nees_ukf") +
    (scened ? ",gospa_m,missed_truths,false_tracks,id_switches" : "");
  const rows = review(frames, id).samples.flatMap((t, i) =>
    t
      ? [
          [
            frames[i].seq,
            frames[i].time.toFixed(2),
            id,
            ...[...t.mean, t.nis, t.avg, t.limit].map(decimal),
            t.flags & 1,
            ...(independent ? [frames[i].tracks] : [frames[i].ekf, frames[i].sigma]).map((tracks) => {
              const value = tracks?.find((v) => v.id === id)?.nees;
              return Number.isFinite(value) ? String(value) : "";
            }),
            ...(scened ? sceneColumns(frames[i].scene) : []),
          ].join(","),
        ]
      : [],
  );
  return [header, ...rows].join("\r\n") + "\r\n";
}
