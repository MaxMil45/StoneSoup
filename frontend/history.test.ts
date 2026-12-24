import { describe, expect, it } from "vitest";
import { decode } from "./frame.ts";
import { csv, HistoryBuffer, review, type Frame } from "./history.ts";
import { buffer, join, paired, sceneBytes, ss01, ssp1, type Row } from "./testing.ts";

const single = (seq: number, rows: Row[], truth?: number[][]) =>
  decode(buffer(ss01(seq, seq * 0.05, rows, truth)));
const alert = (id: number, avg: number): Row => ({ id, flags: 1, avg });
const calm = (id: number): Row => ({ id, flags: 0 });
const filled = (n: number, from = 0) => Array.from({ length: n }, (_, i) => single(from + i, [calm(1)]));

describe("HistoryBuffer", () => {
  it("follows the newest frame while playing live", () => {
    const h = new HistoryBuffer();
    filled(3).forEach((f) => h.push(f));
    expect(h.cursor).toBe(2);
    expect(h.atLive).toBe(true);
  });

  it("stops following when you seek", () => {
    const h = new HistoryBuffer();
    filled(5).forEach((f) => h.push(f));
    h.seek(1);
    expect(h.playing).toBe(false);
    expect(h.atLive).toBe(false);
    h.push(single(5, [calm(1)]));
    expect(h.cursor).toBe(1);
    expect(h.live).toHaveLength(6);
  });

  it("clamps seeks to the buffer", () => {
    const h = new HistoryBuffer();
    filled(3).forEach((f) => h.push(f));
    h.seek(-5);
    expect(h.cursor).toBe(0);
    h.seek(99);
    expect(h.cursor).toBe(2);
  });

  it("evicts the oldest live frame at capacity and keeps following", () => {
    const h = new HistoryBuffer();
    h.capacity = 3;
    filled(5).forEach((f) => h.push(f));
    expect(h.live.map((f) => f.seq)).toEqual([2, 3, 4]);
    expect(h.frames).toBe(h.live);
    expect(h.cursor).toBe(2);
  });

  it("preserves a paused window when the live ring evicts", () => {
    const h = new HistoryBuffer();
    h.capacity = 3;
    filled(3).forEach((f) => h.push(f));
    h.seek(0);
    h.push(single(3, [calm(1)]));
    h.push(single(4, [calm(1)]));
    expect(h.frames).not.toBe(h.live);
    expect(h.frames.map((f) => f.seq)).toEqual([0, 1, 2]);
    expect(h.live.map((f) => f.seq)).toEqual([2, 3, 4]);
    expect(h.cursor).toBe(0);
    h.resumeLive();
    expect(h.frames).toBe(h.live);
    expect(h.cursor).toBe(2);
    expect(h.playing).toBe(true);
  });

  it("evicts by estimated memory when frames are large", () => {
    const h = new HistoryBuffer();
    const big = { ...single(0, [calm(1)]), raw: new ArrayBuffer(100 * 1024 * 1024) } as Frame;
    h.push(big);
    h.push({ ...big, seq: 1 } as Frame);
    expect(h.live).toHaveLength(1);
    expect(h.live[0].seq).toBe(1);
  });
});

describe("review", () => {
  it("keeps one peak, the highest ANIS, for each uninterrupted run of alerts", () => {
    const frames = [
      single(0, [calm(1)]),
      single(1, [alert(1, 5)]),
      single(2, [alert(1, 9)]), // Peak of the first run.
      single(3, [alert(1, 6)]),
      single(4, [calm(1)]),
      single(5, [alert(1, 4)]), // Second run.
      single(6, [calm(1)]),
    ];
    const { peaks, samples } = review(frames, 1);
    expect(peaks).toEqual([2, 5]);
    expect(samples).toHaveLength(7);
  });

  it("never counts a row with no score as an alert", () => {
    const blank = { id: 1, flags: 4, nis: NaN, avg: NaN, limit: NaN };
    const frames = [single(0, [alert(1, 5)]), single(1, [blank]), single(2, [alert(1, 4)])];
    expect(review(frames, 1).peaks).toEqual([0, 2]);
  });

  it("splits a run at a sequence gap", () => {
    const frames = [single(0, [alert(1, 5)]), single(1, [alert(1, 6)]), single(3, [alert(1, 4)])];
    expect(review(frames, 1).peaks).toEqual([1, 2]);
  });

  it("splits a run when the track is absent", () => {
    const frames = [single(0, [alert(1, 5)]), single(1, [calm(2)]), single(2, [alert(1, 4)])];
    const { peaks, samples } = review(frames, 1);
    expect(peaks).toEqual([0, 2]);
    expect(samples[1]).toBeUndefined();
  });

  it("ignores other tracks and coasting rows without the alert flag", () => {
    const frames = [single(0, [alert(2, 9), { id: 1, flags: 2 }])];
    expect(review(frames, 1).peaks).toEqual([]);
  });
});

describe("csv", () => {
  const mean = [1.5, 2, 3.25, 4, 5, 6];
  const zero = [Array(6).fill(0)];

  it("writes the single-filter layout with blank NEES columns when there is no truth", () => {
    const text = csv([single(0, [{ id: 4, mean, nis: 2.5, avg: 3, limit: 4.5 }])], 4);
    expect(text.split("\r\n")).toEqual([
      "sequence,time_s,track_id,east_m,ve_mps,north_m,vn_mps,up_m,vu_mps,nis,anis,anis_upper,alert,nees_ekf,nees_ukf",
      "0,0.00,4,1.5,2,3.25,4,5,6,2.5,3,4.5,0,,",
      "",
    ]);
  });

  it("fills NEES for the single filter that has truth and leaves the other blank", () => {
    const f = single(1, [{ id: 4, mean: [1, 0, 2, 0, 3, 0], flags: 1 }], zero);
    const [, line] = csv([f], 4).split("\r\n");
    expect(line.split(",").slice(-3)).toEqual(["1", "14", ""]);
  });

  it("writes NEES for both filters of a paired frame", () => {
    const f = decode(buffer(paired(0, 0, [{ id: 4, mean: [1, 0, 2, 0, 3, 0] }], zero)));
    const [header, line] = csv([f], 4).split("\r\n");
    expect(header.endsWith("alert,nees_ekf,nees_ukf")).toBe(true);
    expect(line.split(",").slice(-2)).toEqual(["14", "14"]);
  });

  it("uses a single nees column for independent trackers and the selected side's tracks", () => {
    const f = decode(buffer(ssp1(
      ss01(0, 0, [{ id: 4, mean: [1, 0, 2, 0, 3, 0] }], zero),
      ss01(0, 0, [{ id: 4, mean: [2, 0, 0, 0, 0, 0] }], zero),
    )));
    const [header, a] = csv([f], 4).split("\r\n");
    expect(header.endsWith("alert,nees")).toBe(true);
    expect(a.split(",").slice(-1)).toEqual(["14"]);
    const b = decode(buffer(ssp1(
      ss01(0, 0, [{ id: 4, mean: [1, 0, 2, 0, 3, 0] }], zero),
      ss01(0, 0, [{ id: 4, mean: [2, 0, 0, 0, 0, 0] }], zero),
    )), true);
    expect(csv([b], 4).split("\r\n")[1].split(",").slice(-1)).toEqual(["4"]);
  });

  it("leaves NEES blank where it is unavailable", () => {
    // Zero velocity variance keeps the position covariance valid for drawing but is not positive definite.
    const f = single(0, [{ id: 4, sd: [1, 0, 1, 1, 1, 1] }], zero);
    expect(f.tracks[0].nees).toBeNaN();
    expect(csv([f], 4).split("\r\n")[1].split(",").slice(-2)).toEqual(["", ""]);
  });

  it("appends the frame's scene metrics when any frame has them", () => {
    const scened = decode(buffer(join(ss01(0, 0, [{ id: 4 }], zero), sceneBytes([12.5, 2.5, 1, 0, 3]))));
    const plain = single(1, [{ id: 4 }], zero);
    const [header, a, b] = csv([scened, plain], 4).split("\r\n");
    expect(header.endsWith("nees_ukf,gospa_m,missed_truths,false_tracks,id_switches")).toBe(true);
    expect(a.split(",").slice(-4)).toEqual(["12.5", "1", "0", "3"]);
    expect(b.split(",").slice(-4)).toEqual(["", "", "", ""]);
    expect(csv([plain], 4).split("\r\n")[0].endsWith("nees_ukf")).toBe(true);
  });

  it("leaves the score columns blank for a row with no score", () => {
    const f = single(0, [{ id: 4, flags: 4, nis: NaN, avg: NaN, limit: NaN, mean: [1.5, 2, 3.25, 4, 5, 6] }]);
    const fields = csv([f], 4).split("\r\n")[1].split(",");
    expect(fields.slice(3, 9)).toEqual(["1.5", "2", "3.25", "4", "5", "6"]);
    expect(fields.slice(9, 13)).toEqual(["", "", "", "0"]); // nis, anis, anis_upper, alert
  });

  it("skips frames where the track is absent and ends every line with CRLF", () => {
    const text = csv([single(0, [calm(1)]), single(1, [calm(2)]), single(2, [calm(1)])], 1);
    expect(text.endsWith("\r\n")).toBe(true);
    expect(text.split("\r\n")).toHaveLength(4); // Header, two rows, trailing empty string.
    expect(text.split("\r\n")[2].startsWith("2,0.10,1,")).toBe(true);
  });

  it("round-trips binary32 values with the fewest digits", () => {
    const text = csv([single(0, [{ id: 1, mean: [0.1, -0, 1e-7, 123456.79, 1 / 3, 16777216], nis: 0.3 }])], 1);
    const fields = text.split("\r\n")[1].split(",");
    expect(fields.slice(3, 9)).toEqual(["0.1", "-0", "1e-7", "123456.79", "0.33333334", "16777216"]);
    expect(fields[9]).toBe("0.3");
  });
});

it("drops the old run's frames when a new run takes over", () => {
  const h = new HistoryBuffer();
  filled(4).forEach((f) => h.push(f));
  const next = filled(2);
  next.forEach((f) => h.push(f));
  h.seek(1);
  h.restart(next[0]);
  expect(h.live).toEqual(next);
  expect(h.atLive).toBe(true);
  h.restart();
  expect(h.live).toHaveLength(0);
});
