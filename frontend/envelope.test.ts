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

import { band, ensemble, verdict } from "./consistency.ts";
import scipy from "./dof.json";
it("uses original dimensions for score, plot band and ensemble", () => {
  const rows = [
    { id: 1, mean: [1, 1, 1, 1, 100, 100] },
    { id: 2, mean: [1, 1, 1, 1, 1, 1] },
  ];
  const msg = ss01(0, 0, rows, [Array(6).fill(0), Array(6).fill(0)]);
  const dims = (n: number, m: number) => [n, m, ...Array(8).fill(0)];
  const frame = decode(
    buffer(wrap(msg, "DIMS", [...dims(4, 4), ...dims(6, 6)])),
  );
  const [a, b] = frame.tracks;
  expect([a.nees, b.nees]).toEqual([4, 6]);
  const stats = ensemble(frame.tracks, frame.truth);
  expect(stats.mean).toBe(5);
  for (const i of [0, 1]) {
    expect(band(a)[i]).toBeCloseTo(scipy[4][i], 8);
    expect(band(b)[i]).toBeCloseTo(scipy[6][i], 8);
    expect(stats.bounds[i]).toBeCloseTo(scipy[10][i] / 2, 8);
  }
  const mismatch = decode(
    buffer(wrap(msg, "DIMS", [...dims(4, 6), ...dims(6, 6)])),
  );
  expect(mismatch.tracks[0].nees).toBeNaN();
  expect(ensemble(mismatch.tracks, mismatch.truth).mean).toBe(6);
  expect(ensemble(frame.tracks, []).mean).toBeNaN();
  a.nees = NaN;
  expect(ensemble(frame.tracks, frame.truth).mean).toBeNaN();
});

it("explains only high ANIS, in each tracker's row order", () => {
  const a = ss01(0, 0, [{ id: 1, flags: 1 }, { id: 2 }]);
  const b = ss01(0, 0, [{ id: 1, flags: 1 }]);
  const msg = ssp1(a, b);
  const raw = buffer(wrap(msg, "diag", [1, 3, 4]));
  const [alert, nominal] = decode(raw).tracks;
  expect(verdict(alert, false).words).toContain("turning left");
  expect(verdict(nominal, false).words).not.toContain("offset");
  expect(verdict(decode(raw, true).tracks[0], false).words).toContain("too low");
  expect(verdict({ ...alert, cause: 3 }, false).words).toContain("three tracks");
  expect(verdict({ ...alert, cause: 5 }, false).words).toContain("bearing is probably off");
  expect(verdict({ ...alert, cause: 6 }, false).words).toContain("range is probably off");
  expect(verdict({ ...alert, cause: 7 }, false).words).toContain("clock is probably off");
  expect(verdict({ ...alert, cause: 8 }, false).words).toContain("unclear");
  expect(verdict(decode(buffer(a)).tracks[0], false).words).toContain("unclear");
  expect(() => decode(buffer(wrap(msg, "diag", [1])))).toThrow("Invalid diag length");
});
