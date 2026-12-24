import { parseDetections, type Detections } from "./detections.ts";
import { unwrap } from "./envelope.ts";
import { cholesky, nees } from "./consistency.ts";

const L3 = new Float64Array(9);
// Factor the transmitted float32 values in binary64 using the shared `cholesky` routine and keep
// L in column order for GPU upload. The producer (`_factor_position` in monitor.py) runs the same
// loop, so both sides accept the same covariances. Only the upload to the GPU rounds to float32.
export function factor(cov: ArrayLike<number>) {
  if (cov.length !== 6 || !cholesky(cov, 3, L3)) throw Error("Invalid SS01 state");
  return [L3[0], L3[3], L3[6], L3[4], L3[7], L3[8]];
}

function unpack(buf: ArrayBuffer, offset: number, size: number) {
  const d = new DataView(buf, offset, size),
    u = (o: number) => d.getUint32(o, true),
    f = (o: number) => d.getFloat32(o, true);
  if (u(0) !== 0x31305353 || size !== 16 + 128 * u(8))
    throw Error("Invalid SS01 frame");
  if (!Number.isFinite(f(12))) throw Error("Invalid SS01 state");
  const tracks = [], ids = new Set<number>();
  const floats = new Float32Array(buf, offset, size / 4);
  for (let p = 16; p < size; p += 128) {
    if (ids.has(u(p))) throw Error("Invalid SS01 state");
    ids.add(u(p));
    // Flag bit 2 marks a row with no NIS: its three scores must be NaN; scored rows must be finite.
    const unscored = (d.getUint8(p + 5) & 4) !== 0;
    for (let j = p / 4 + 2; j < p / 4 + 29; j++)
      if (!Number.isFinite(floats[j])) throw Error("Invalid SS01 state");
    for (let j = p / 4 + 29; j < p / 4 + 32; j++)
      if (unscored ? !Number.isNaN(floats[j]) : !Number.isFinite(floats[j]))
        throw Error("Invalid SS01 state");
    const upper = floats.subarray(p / 4 + 8, p / 4 + 29);
    const cov = [upper[0], upper[2], upper[4], upper[11], upper[13], upper[18]];
    tracks.push({
      id: u(p),
      type: d.getUint8(p + 4),
      flags: d.getUint8(p + 5),
      cause: 0,
      near: NaN,
      dof: d.getUint16(p + 6, true),
      mean: floats.subarray(p / 4 + 2, p / 4 + 8),
      upper,
      stateDim: 6, truthDim: 6, jitter: 0, legacy: true,
      nees: NaN,
      cov,
      lower: factor(cov),
      nis: f(p + 116),
      avg: f(p + 120),
      limit: f(p + 124),
    });
  }
  return { seq: u(4), time: f(12), tracks };
}

function decodeSS01(buf: ArrayBuffer, ukf = false, singleOnly = false) {
  if (buf.byteLength < 16) throw Error("Missing header");
  const d = new DataView(buf),
    n = d.getUint32(8, true),
    size = 16 + 128 * n;
  const paired = buf.byteLength === 2 * size + 24 * n;
  // A single frame with truth may end with an SM01 scene trailer.
  const scened = buf.byteLength === size + 24 * n + 24;
  const singleTruth = scened || buf.byteLength === size + 24 * n;
  if ((singleOnly && paired) || n > 1024 || (!paired && !singleTruth && buf.byteLength !== size))
    throw Error("Invalid frame size");
  const scene = scened ? unpackScene(buf, size + 24 * n) : undefined;
  const base = unpack(buf, 0, size);
  const other = paired ? unpack(buf, size, size) : undefined;
  if (
    other &&
    (other.seq !== base.seq ||
      other.time !== base.time ||
      other.tracks.some(
        (t, i) =>
          t.id !== base.tracks[i].id ||
          t.type !== 2 ||
          base.tracks[i].type !== 1,
      ))
  )
    throw Error("Unmatched filter frames");
  const ekf = base.tracks,
    sigma = other?.tracks;
  const truth = paired || singleTruth
    ? ekf.map((t, i) => {
        const offset = (paired ? 2 : 1) * size + i * 24;
        const row = new Float32Array(buf, offset, 6);
        if (!paired && row.every(Number.isNaN)) return undefined;
        if (!row.every(Number.isFinite)) throw Error("Invalid ground truth");
        t.nees = nees(t.mean, row, t.upper);
        if (sigma) sigma[i].nees = nees(sigma[i].mean, row, sigma[i].upper);
        return row;
      })
    : undefined;
  return {
    ...base,
    tracks: ukf && sigma ? sigma : ekf,
    ekf,
    sigma,
    truth,
    scene,
    raw: buf,
  };
}

export type Scene = {
  gospa: number;
  localisation: number;
  missed: number;
  false: number;
  switches: number;
};

// SM01 then five float32: GOSPA, localisation, missed truths, false tracks, ID switches.
function unpackScene(buf: ArrayBuffer, offset: number): Scene {
  const d = new DataView(buf, offset, 24);
  if (d.getUint32(0, true) !== 0x31304d53) throw Error("Invalid scene trailer");
  const [gospa, localisation, missed, falseTracks, switches] = [4, 8, 12, 16, 20].map(
    (o) => d.getFloat32(o, true),
  );
  if (
    ![gospa, localisation].every((x) => Number.isFinite(x) && x >= 0) ||
    ![missed, falseTracks, switches].every((x) => Number.isInteger(x) && x >= 0 && x <= 2 ** 24)
  )
    throw Error("Invalid scene trailer");
  return { gospa, localisation, missed, false: falseTracks, switches };
}

type Single = Pick<ReturnType<typeof decodeSS01>, "tracks" | "truth" | "scene">;
type Frame = ReturnType<typeof decodeSS01> & { pair?: Single[]; detections?: Detections };

export function decode(raw: ArrayBuffer, ukf = false): Frame {
  const { message, blocks } = unwrap(raw);
  const frame = legacy(message, ukf);
  const dims = blocks.get("DIMS");
  if (dims) {
    const sides = frame.pair ?? [frame, ...(frame.sigma ? [{tracks:frame.sigma,truth:frame.truth}] : [])];
    if (dims.length !== sides.reduce((n,s)=>n+s.tracks.length*10,0)) throw Error("Invalid DIMS length");
    const view = new DataView(dims.buffer,dims.byteOffset,dims.length);
    let i = 0;
    for (const side of sides) side.tracks.forEach((row,j)=>{
      const actual=side.truth?.[j];
      const n=dims[i], m=dims[i+1], jitter=view.getFloat64(i+2,true);
      i+=10;
      if (![4,6].includes(n) || !(actual ? [4,6] : [0]).includes(m) || !Number.isFinite(jitter) || jitter<0) throw Error("Invalid DIMS row");
      Object.assign(row,{stateDim:n,truthDim:m,jitter,legacy:false});
      row.nees = actual && n===m ? nees(row.mean,actual,row.upper,n) : NaN;
    });
  }
  const diag = blocks.get("diag");
  if (diag) {
    const sides = frame.pair ?? [frame];
    if (diag.length !== sides.reduce((n, side) => n + side.tracks.length, 0))
      throw Error("Invalid diag length");
    let i = 0;
    for (const side of sides) for (const row of side.tracks) row.cause = diag[i++];
  }
  // A coasting row: standard deviations between its prediction and the closest detection it could have used.
  const near = blocks.get("near");
  if (near) {
    const rows = (frame.pair ?? [frame]).flatMap((side) => side.tracks);
    if (near.length !== rows.length * 4) throw Error("Invalid near length");
    const view = new DataView(near.buffer, near.byteOffset, near.length);
    rows.forEach((row, i) => (row.near = view.getFloat32(4 * i, true)));
  }
  const dets = blocks.get("dets");
  if (dets) {
    const sides = frame.pair ?? [frame];
    frame.detections = parseDetections(dets, sides.map((side) => new Set(side.tracks.map((t) => t.id))));
  }
  if (blocks.size || raw !== message) frame.raw = raw;
  return frame;
}

function legacy(buf: ArrayBuffer, ukf: boolean): Frame {
  const d = new DataView(buf);
  if (buf.byteLength < 4 || d.getUint32(0) !== 0x53535031)
    return decodeSS01(buf, ukf);
  if (buf.byteLength < 44) throw Error("Incomplete SSP1 frame");
  const end = 8 + d.getUint32(4, true);
  if (end + 4 > buf.byteLength || end + 4 + d.getUint32(end, true) !== buf.byteLength)
    throw Error("Invalid SSP1 lengths");
  const a = decodeSS01(buf.slice(8, end), false, true);
  const b = decodeSS01(buf.slice(end + 4), false, true);
  if (a.seq !== b.seq || a.time !== b.time)
    throw Error("Unmatched tracker frames");
  const pair = [a, b].map(({ tracks, truth, scene }) => ({ tracks, truth, scene }));
  return { ...a, ...pair[Number(ukf)], pair, raw: buf };
}

export type Metadata = Record<string, unknown>;
const maxMetadata = 64 * 1024;
const maxRecording = 32 * 1024 * 1024;

export function saveSession(
  frames: ReturnType<typeof decode>[],
  metadata: Metadata,
  source: "live" | "file",
) {
  const json = new TextEncoder().encode(JSON.stringify({
    ...metadata, saved_at: new Date().toISOString(), frame_count: frames.length, source,
  }));
  if (json.length > maxMetadata) throw Error("Metadata exceeds 64 KiB");
  const size = new DataView(new ArrayBuffer(4));
  size.setUint32(0, json.length, true);
  if (frames.reduce((n, f) => n + 4 + f.raw.byteLength, 8 + json.length) > maxRecording)
    throw Error("Session exceeds 32 MiB. Reconnect in a fresh tab and save a shorter capture.");
  const parts: BlobPart[] = ["SSR2", size.buffer, json];
  for (const f of frames) {
    const length = new DataView(new ArrayBuffer(4));
    length.setUint32(0, f.raw.byteLength, true);
    parts.push(length.buffer, f.raw);
  }
  const blob = new Blob(parts, { type: "application/octet-stream" });
  if (blob.size > maxRecording || !frames.length || frames.length > 1600)
    throw Error("Invalid recording size");
  return blob;
}
export function openSession(data: ArrayBuffer, ukf = false) {
  const d = new DataView(data),
    frames: ReturnType<typeof decode>[] = [];
  if (data.byteLength < 8 || data.byteLength > maxRecording)
    throw Error("Invalid recording size");
  let offset = 4;
  let metadata: Metadata = {};
  if (d.getUint32(0) === 0x53535232) {
    const length = d.getUint32(4, true);
    offset = 8 + length;
    if (length > maxMetadata || offset >= data.byteLength)
      throw Error("Invalid metadata length");
    metadata = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(
      new Uint8Array(data, 8, length),
    ));
    if (!metadata || typeof metadata !== "object" || Array.isArray(metadata))
      throw Error("Invalid metadata");
  } else if (d.getUint32(0) !== 0x53535231)
    throw Error("Invalid recording");
  while (offset < data.byteLength) {
    if (offset + 4 > data.byteLength) throw Error("Missing frame length");
    const length = d.getUint32(offset, true);
    offset += 4;
    if (frames.length >= 1600 || offset + length > data.byteLength)
      throw Error("Invalid recording length");
    const f = decode(data.slice(offset, offset + length), ukf);
    frames.push(f);
    offset += length;
  }
  return { frames, metadata };
}

// Eigenvalues of a real symmetric matrix from its centered characteristic polynomial.
export function eigen([a, b, c, d, e, f]: number[]) {
  const q = (a + d + f) / 3;
  a -= q;
  d -= q;
  f -= q;
  const p = Math.sqrt(
    (a * a + d * d + f * f + 2 * (b * b + c * c + e * e)) / 6,
  );
  if (!p) return [q, q, q];
  const det = a * d * f + 2 * b * c * e - a * e * e - d * c * c - f * b * b;
  const phi = Math.acos(Math.max(-1, Math.min(1, det / (2 * p ** 3)))) / 3;
  return [0, -1, 1].map(
    (i) => q + 2 * p * Math.cos(phi + (i * 2 * Math.PI) / 3),
  );
}
