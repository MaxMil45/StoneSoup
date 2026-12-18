import { expect, it } from "vitest";
import { lanes, destination } from "./lifecycle.ts";
import { decode } from "./frame.ts";
import { buffer, ss01, ssp1 } from "./testing.ts";
it("splits coasts, omissions, dropped sequences and loops without mixing trackers", () => {
  const frames = [0, 1, 2, 3, 6, 0].map((seq, i) =>
    decode(
      buffer(
        ssp1(
          ss01(seq, seq, i === 2 ? [] : [{ id: 1, flags: i === 1 ? 2 : 1 }]),
          ss01(seq, seq, [{ id: 1 }]),
        ),
      ),
    ),
  );
  const a = lanes(frames, 1);
  expect(a.spans.map((s) => s.start)).toEqual([0, 1, 3, 4, 5]);
  expect(a.peaks).toEqual([0, 3, 4, 5]);
  expect(destination(a.stops, 1, "ArrowRight")).toBe(3);
  expect(destination(a.stops, 4, "ArrowLeft")).toBe(3);
  for (const f of frames) Object.assign(f, f.pair![1]);
  expect(lanes(frames, 1).peaks).toEqual([]);
});
