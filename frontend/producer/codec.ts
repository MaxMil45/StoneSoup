// SS01 frame and SSR2 recording writer for producers written in TypeScript. No DOM or Node imports, so the
// same code runs in a browser and in Node. It writes the bytes stonesoup_webgpu_codec writes for the same
// numbers; tests/fixtures/golden_frame.json holds the shared vectors.
export const FILTER_GENERIC = 0;
export const FILTER_EKF = 1;
export const FILTER_UKF = 2;
export const FILTER_PARTICLE = 3;
export const FLAG_ALERT = 1;
export const FLAG_COASTING = 2;
export const FLAG_UNSCORED = 4;

export const HEADER_BYTES = 16;
export const ROW_BYTES = 128;

export type ProducerRow = {
  id: number;
  /** East, vE, North, vN, Up, vU in metres and metres per second. */
  mean: ArrayLike<number>;
  /** 6 x 6 covariance as 36 numbers row-major or rows of 6, or its 21 upper-triangle values row-major. */
  cov: ArrayLike<number> | ArrayLike<ArrayLike<number>>;
  /** Defaults to FILTER_GENERIC, so a producer does not claim to be an EKF. */
  filter?: number;
  flags?: number;
  dof?: number;
  /** Omit, or give NaN, for an unscored row: flag bit 2 is then set. */
  nis?: number;
  avg?: number;
  limit?: number;
};

function integer(value: number, max: number, what: string) {
  if (!Number.isInteger(value) || value < 0 || value > max) throw new RangeError(`${what} must be an integer from 0 to ${max}`);
  return value;
}

function upper(cov: ProducerRow["cov"]) {
  const flat: number[] = [];
  for (const item of Array.from(cov as ArrayLike<unknown>))
    if (typeof item === "number") flat.push(item);
    else flat.push(...Array.from(item as ArrayLike<number>));
  if (flat.length === 21) return flat;
  if (flat.length !== 36) throw new RangeError("cov must hold 36 or 21 numbers");
  const out: number[] = [];
  for (let i = 0; i < 6; i++) for (let j = i; j < 6; j++) out.push(flat[i * 6 + j]);
  return out;
}

/** Pack rows into one bare SS01 packet. */
export function packFrame(seq: number, seconds: number, rows: readonly ProducerRow[]) {
  const out = new Uint8Array(HEADER_BYTES + ROW_BYTES * rows.length);
  const view = new DataView(out.buffer);
  out.set([0x53, 0x53, 0x30, 0x31]);
  view.setUint32(4, integer(seq, 0xffffffff, "seq"), true);
  view.setUint32(8, rows.length, true);
  view.setFloat32(12, seconds, true);
  rows.forEach((row, i) => {
    const at = HEADER_BYTES + i * ROW_BYTES;
    const scores = [row.nis ?? NaN, row.avg ?? NaN, row.limit ?? NaN];
    const scored = scores.every((v) => !Number.isNaN(v));
    view.setUint32(at, integer(row.id, 0xffffffff, "id"), true);
    view.setUint8(at + 4, integer(row.filter ?? FILTER_GENERIC, 255, "filter"));
    view.setUint8(at + 5, integer((row.flags ?? 0) | (scored ? 0 : FLAG_UNSCORED), 255, "flags"));
    view.setUint16(at + 6, integer(row.dof ?? 3, 0xffff, "dof"), true);
    const mean = Array.from(row.mean);
    if (mean.length !== 6) throw new RangeError("mean must hold 6 numbers");
    const floats = [...mean, ...upper(row.cov), ...(scored ? scores : [NaN, NaN, NaN])];
    floats.forEach((v, k) => view.setFloat32(at + 8 + 4 * k, v, true));
  });
  return out;
}

/** An SSR2 recording (SSR1 without metadata) holding the given wire messages. */
export function packRecording(packets: readonly Uint8Array[], metadata?: Record<string, unknown>) {
  const raw = metadata === undefined ? undefined : new TextEncoder().encode(JSON.stringify(metadata));
  if (raw && raw.length > 65536) throw new RangeError("Recording metadata is limited to 65,536 bytes");
  const total = (raw ? 8 + raw.length : 4) + packets.reduce((n, p) => n + 4 + p.length, 0);
  const out = new Uint8Array(total);
  const view = new DataView(out.buffer);
  let at = 4;
  out.set([0x53, 0x53, 0x52, raw ? 0x32 : 0x31]);
  if (raw) {
    view.setUint32(4, raw.length, true);
    out.set(raw, 8);
    at = 8 + raw.length;
  }
  for (const packet of packets) {
    view.setUint32(at, packet.length, true);
    out.set(packet, at + 4);
    at += 4 + packet.length;
  }
  return out;
}
