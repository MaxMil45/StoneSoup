import { expect, it } from "vitest";
import { decode, saveSession, openSession } from "./frame.ts";
import { join, ss01, ssp1, buffer } from "./testing.ts";

export function wrap(message: Uint8Array, tag = "note", data = [111, 107]) {
  const u32 = (n: number) => new Uint8Array(new Uint32Array([n]).buffer);
  const ascii = (s: string) => new TextEncoder().encode(s);
  return join(
    ascii("SSX1"),
    u32(1),
    u32(message.length),
    message,
    ascii(tag),
    u32(data.length),
    data,
  );
}
it("preserves optional blocks on empty SS01 and SSP1", async () => {
  const a = ss01(7, 1.5, []);
  for (const msg of [a, ssp1(a, a)]) {
    const bytes = wrap(msg);
    const f = decode(buffer(bytes));
    expect(f.seq).toBe(7);
    expect(!!f.pair).toBe(msg !== a);
    expect(
      openSession(await saveSession([f], {}, "file").arrayBuffer()).frames[0]
        .raw,
    ).toEqual(buffer(bytes));
    expect(() => decode(buffer(bytes.slice(0, -1)))).toThrow();
    expect(() => decode(buffer(wrap(msg, "NOPE")))).toThrow(
      /update the viewer/,
    );
    expect(() => decode(buffer(join(bytes, bytes.slice(-10))))).toThrow();
  }
});
