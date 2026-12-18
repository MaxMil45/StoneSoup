// Builders for hand-made SS01, SSP1 and SSR packets, shared by the unit tests.
export const DIAGONAL = [0, 6, 11, 15, 18, 20]; // Indices of the diagonal in the packed upper triangle.

export type Row = {
  id: number;
  type?: number;
  flags?: number;
  dof?: number;
  mean?: number[];
  sd?: number[]; // Independent standard deviations, so P = diag(sd²).
  upper?: number[]; // Overrides sd with a full packed covariance.
  nis?: number;
  avg?: number;
  limit?: number;
};

export function row(r: Row) {
  const b = new DataView(new ArrayBuffer(128));
  b.setUint32(0, r.id, true);
  b.setUint8(4, r.type ?? 1);
  b.setUint8(5, r.flags ?? 0);
  b.setUint16(6, r.dof ?? 3, true);
  (r.mean ?? [r.id * 10, 1, r.id * 20, 2, 300, 0]).forEach((v, i) => b.setFloat32(8 + 4 * i, v, true));
  const upper = r.upper ?? Array.from({ length: 21 }, () => 0);
  if (!r.upper) (r.sd ?? [1, 1, 1, 1, 1, 1]).forEach((s, i) => (upper[DIAGONAL[i]] = s * s));
  upper.forEach((v, i) => b.setFloat32(32 + 4 * i, v, true));
  b.setFloat32(116, r.nis ?? 1, true);
  b.setFloat32(120, r.avg ?? 1, true);
  b.setFloat32(124, r.limit ?? 7.8, true);
  return new Uint8Array(b.buffer);
}

export function join(...parts: ArrayLike<number>[]) {
  const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
  let at = 0;
  for (const p of parts) {
    out.set(p as ArrayLike<number>, at);
    at += p.length;
  }
  return out;
}

export function truthBytes(rows: number[][]) {
  const f = new Float32Array(rows.flat());
  return new Uint8Array(f.buffer);
}

export function ss01(seq: number, seconds: number, rows: Row[], truth?: number[][]) {
  const h = new DataView(new ArrayBuffer(16));
  h.setUint32(0, 0x31305353, true); // "SS01" read little endian, as the decoder does
  h.setUint32(4, seq, true);
  h.setUint32(8, rows.length, true);
  h.setFloat32(12, seconds, true);
  return join(new Uint8Array(h.buffer), ...rows.map(row), ...(truth ? [truthBytes(truth)] : []));
}

/** The SM01 scene trailer: GOSPA, localisation, missed, false, switches. */
export function sceneBytes(values: number[], magic = "SM01") {
  const b = new DataView(new ArrayBuffer(24));
  new TextEncoder().encode(magic).forEach((c, i) => b.setUint8(i, c));
  values.forEach((v, i) => b.setFloat32(4 + 4 * i, v, true));
  return new Uint8Array(b.buffer);
}

/** An EKF frame, a UKF frame with filter type 2, then truth rows (the /compare message). */
export function paired(seq: number, seconds: number, rows: Row[], truth: number[][]) {
  return join(
    ss01(seq, seconds, rows.map((r) => ({ ...r, type: 1 }))),
    ss01(seq, seconds, rows.map((r) => ({ ...r, type: 2 }))),
    truthBytes(truth),
  );
}

const u32 = (n: number) => {
  const b = new DataView(new ArrayBuffer(4));
  b.setUint32(0, n, true);
  return new Uint8Array(b.buffer);
};

/** SSP1: ASCII magic, then each tracker's message with a uint32 byte length. */
export function ssp1(a: Uint8Array, b: Uint8Array) {
  return join(new TextEncoder().encode("SSP1"), u32(a.length), a, u32(b.length), b);
}

export function ssr1(messages: Uint8Array[]) {
  return join(new TextEncoder().encode("SSR1"), ...messages.flatMap((m) => [u32(m.length), m]));
}

export function ssr2(metadata: object, messages: Uint8Array[]) {
  const json = new TextEncoder().encode(JSON.stringify(metadata));
  return join(new TextEncoder().encode("SSR2"), u32(json.length), json, ...messages.flatMap((m) => [u32(m.length), m]));
}

export const buffer = (bytes: Uint8Array) =>
  bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength) as ArrayBuffer;
