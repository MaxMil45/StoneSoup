const newer = "Newer format, update the viewer";
export function unwrap(raw: ArrayBuffer) {
  const view = new DataView(raw);
  const blocks = new Map<string, Uint8Array>();
  if (raw.byteLength < 4 || view.getUint32(0) !== 0x53535831)
    return { message: raw, blocks };
  if (raw.byteLength < 12 || raw.byteLength > 1048576)
    throw Error("Invalid SSX1 length");
  if (view.getUint32(4, true) !== 1) throw Error(newer);
  const end = 12 + view.getUint32(8, true);
  if (
    end < 28 ||
    end > raw.byteLength ||
    ![0x53533031, 0x53535031].includes(view.getUint32(12))
  )
    throw Error("Invalid legacy length");
  let pos = end;
  while (pos < raw.byteLength) {
    if (blocks.size >= 32 || pos + 8 > raw.byteLength)
      throw Error("Invalid block header");
    const key = String.fromCharCode(...new Uint8Array(raw, pos, 4));
    const size = view.getUint32(pos + 4, true);
    pos += 8;
    if (
      !/^[a-zA-Z][a-zA-Z0-9]{3}$/.test(key) ||
      blocks.has(key) ||
      pos + size > raw.byteLength
    )
      throw Error("Invalid block");
    if (/^[A-Z]/.test(key) && key !== "DIMS") throw Error(newer);
    blocks.set(key, new Uint8Array(raw, pos, size));
    pos += size;
  }
  return { message: raw.slice(12, end), blocks };
}
