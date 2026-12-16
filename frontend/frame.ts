import { nees } from "./consistency.ts";

// Mirror the shader's Cholesky pivots in float32 before uploading a matrix.
function usableCovariance([a, b, c, d, e, f]: number[]) {
  const round = Math.fround;
  const x = round(Math.sqrt(a));
  const y = round(b / x),
    z = round(c / x);
  const u = round(Math.sqrt(round(d - round(y * y))));
  const v = round(round(e - round(y * z)) / u);
  return x > 0 && u > 0 && round(round(f - round(z * z)) - round(v * v)) > 0;
}

function unpack(buf: ArrayBuffer) {
  const d = new DataView(buf),
    u = (o: number) => d.getUint32(o, true),
    f = (o: number) => d.getFloat32(o, true);
  if (
    buf.byteLength < 16 ||
    u(0) !== 0x31305353 ||
    buf.byteLength !== 16 + 128 * u(8)
  )
    throw Error("Invalid SS01 frame");
  const tracks = Array.from({ length: u(8) }, (_, i) => {
    const p = 16 + i * 128;
    const upper = Array.from({ length: 21 }, (_, j) => f(p + 32 + j * 4));
    return {
      id: u(p),
      type: d.getUint8(p + 4),
      flags: d.getUint8(p + 5),
      dof: d.getUint16(p + 6, true),
      mean: Array.from({ length: 6 }, (_, j) => f(p + 8 + j * 4)),
      upper,
      nees: NaN,
      cov: [0, 2, 4, 11, 13, 18].map((j) => upper[j]),
      nis: f(p + 116),
      avg: f(p + 120),
      limit: f(p + 124),
    };
  });
  if (
    !Number.isFinite(f(12)) ||
    new Set(tracks.map((t) => t.id)).size !== tracks.length ||
    tracks.some(
      (t) =>
        ![...t.mean, ...t.upper, t.nis, t.avg, t.limit].every(
          Number.isFinite,
        ) || !usableCovariance(t.cov),
    )
  )
    throw Error("Invalid SS01 state");
  return { seq: u(4), time: f(12), tracks };
}

function decodeSS01(buf: ArrayBuffer, ukf = false, singleOnly = false) {
  if (buf.byteLength < 16) throw Error("Missing header");
  const d = new DataView(buf),
    n = d.getUint32(8, true),
    size = 16 + 128 * n;
  const paired = buf.byteLength === 2 * size + 24 * n;
  const singleTruth = buf.byteLength === size + 24 * n;
  if ((singleOnly && paired) || n > 1024 || (!paired && !singleTruth && buf.byteLength !== size))
    throw Error("Invalid frame size");
  const base = unpack(buf.slice(0, size));
  const other = paired ? unpack(buf.slice(size, 2 * size)) : undefined;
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
        const row = Array.from({ length: 6 }, (_, j) =>
          d.getFloat32(offset + j * 4, true),
        );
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
    raw: buf,
  };
}

type Single = Pick<ReturnType<typeof decodeSS01>, "tracks" | "truth">;
type Frame = ReturnType<typeof decodeSS01> & { pair?: Single[] };

export function decode(buf: ArrayBuffer, ukf = false): Frame {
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
  const pair = [a, b].map(({ tracks, truth }) => ({ tracks, truth }));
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
