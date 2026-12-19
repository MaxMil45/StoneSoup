// The optional `dets` block of the SSX1 envelope: a scan's detections as ENU points and, per tracker, the
// track that used each one. See docs/formats.md. A detection's ID is its index in the scan.
export const MAX_DETECTIONS = 4096;
export const UNASSIGNED = 0xffffffff;

export type Detections = {
  /** East, north, up in metres per detection (3 numbers each); NaN where the coordinate is unavailable. */
  points: Float32Array;
  /** Per side, the track ID that used each detection, or UNASSIGNED. */
  links: Uint32Array[];
  /** More detections existed than were sent. */
  truncated: boolean;
};

export function parseDetections(data: Uint8Array, trackIds: ReadonlySet<number>[]): Detections {
  if (data.length < 8) throw Error("Invalid dets length");
  const view = new DataView(data.buffer, data.byteOffset, data.length);
  const n = view.getUint32(0, true), sides = data[4], flags = data[5];
  if (n > MAX_DETECTIONS || sides !== trackIds.length || flags > 1 || view.getUint16(6, true) !== 0)
    throw Error("Invalid dets header");
  if (data.length !== 8 + 12 * n + 4 * n * sides) throw Error("Invalid dets length");
  // Copy to aligned arrays: the block sits at an arbitrary offset inside the message.
  const points = new Float32Array(3 * n);
  for (let i = 0; i < 3 * n; i++) {
    points[i] = view.getFloat32(8 + 4 * i, true);
    if (points[i] === Infinity || points[i] === -Infinity) throw Error("Invalid dets position");
  }
  const links = trackIds.map((ids, side) => {
    const out = new Uint32Array(n);
    for (let i = 0; i < n; i++) {
      out[i] = view.getUint32(8 + 12 * n + 4 * (side * n + i), true);
      if (out[i] !== UNASSIGNED && !ids.has(out[i])) throw Error("Invalid dets link");
    }
    return out;
  });
  return { points, links, truncated: flags === 1 };
}
