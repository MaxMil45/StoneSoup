import { describe, expect, it } from "vitest";
import {
  type TrackTableInput,
  buildTrackRows,
  formatScore,
  nextSort,
  sortTrackRows,
} from "./tracksTable.ts";

function makeTrack(overrides: Partial<TrackTableInput> & { id: number }): TrackTableInput {
  return {
    flags: 0,
    nis: 1.5,
    avg: 1.2,
    nees: 4.5,
    ...overrides,
  };
}

describe("tracksTable helpers", () => {
  it("builds rows with alert precedence and masks unmatched NEES / unscored metrics", () => {
    const tracks = [
      makeTrack({ id: 1, flags: 1, nis: 9.2, avg: 5.4, nees: 8.1 }),
      makeTrack({ id: 2, flags: 2, nis: 2.0, avg: 2.1, nees: 3.0 }),
      makeTrack({ id: 3, flags: 4, nis: NaN, avg: NaN, nees: 6.2 }),
      makeTrack({ id: 4, flags: 0, nis: 1.1, avg: 1.0, nees: 2.2 }),
    ];
    const truth = [new Float32Array(6), undefined, new Float32Array(6), undefined];
    const rows = buildTrackRows(tracks, truth, (id) => `T-0${id}`);

    expect(rows.map((r) => r.alertText)).toEqual([
      "\u26a0 Over limit",
      "\u25cc Coasting",
      "\u25cb No score",
      "\u25cf Within limit",
    ]);
    expect(rows[0].isAlert).toBe(true);
    expect(rows[1].nees).toBeNaN();
    expect(rows[2].nis).toBeNaN();
    expect(rows[2].anis).toBeNaN();
    expect(rows[2].nees).toBeCloseTo(6.2);
    expect(formatScore(rows[2].nis)).toBe("\u2014");
    expect(formatScore(rows[0].nis)).toBe("9.20");
  });

  it("sorts numeric columns with NaN pushed to the bottom in both directions", () => {
    const tracks = [
      makeTrack({ id: 1, nis: 2.5, avg: 1.8, nees: 5.0 }),
      makeTrack({ id: 2, flags: 4, nis: NaN, avg: NaN, nees: NaN }),
      makeTrack({ id: 3, nis: 8.4, avg: 4.9, nees: 12.1 }),
      makeTrack({ id: 4, nis: 1.2, avg: 3.3, nees: 2.0 }),
    ];
    const truth = [new Float32Array(6), undefined, new Float32Array(6), new Float32Array(6)];
    const rows = buildTrackRows(tracks, truth, (id) => `T-${id}`);

    expect(sortTrackRows(rows, "nis", "desc").map((r) => r.id)).toEqual([3, 1, 4, 2]);
    expect(sortTrackRows(rows, "nis", "asc").map((r) => r.id)).toEqual([4, 1, 3, 2]);
    expect(sortTrackRows(rows, "anis", "desc").map((r) => r.id)).toEqual([3, 4, 1, 2]);
    expect(sortTrackRows(rows, "nees", "asc").map((r) => r.id)).toEqual([4, 1, 3, 2]);
  });

  it("sorts by alert rank, label and id with deterministic tie-breaking", () => {
    const tracks = [
      makeTrack({ id: 10, flags: 0, avg: 1.0 }),
      makeTrack({ id: 2, flags: 1, avg: 4.5 }),
      makeTrack({ id: 3, flags: 1, avg: 6.2 }),
      makeTrack({ id: 1, flags: 2, avg: 2.0 }),
    ];
    const rows = buildTrackRows(tracks, undefined, (id) => `T-${id}`);

    expect(sortTrackRows(rows, "alert", "desc").map((r) => r.id)).toEqual([3, 2, 1, 10]);
    expect(sortTrackRows(rows, "label", "asc").map((r) => r.id)).toEqual([1, 2, 3, 10]);
    expect(sortTrackRows(rows, "id", "desc").map((r) => r.id)).toEqual([10, 3, 2, 1]);
  });

  it("toggles sort direction on repeat clicks and picks sensible defaults for new columns", () => {
    expect(nextSort("id", "asc", "id")).toEqual({ key: "id", dir: "desc" });
    expect(nextSort("id", "desc", "id")).toEqual({ key: "id", dir: "asc" });
    expect(nextSort("id", "asc", "anis")).toEqual({ key: "anis", dir: "desc" });
    expect(nextSort("anis", "desc", "label")).toEqual({ key: "label", dir: "asc" });
    expect(nextSort("label", "asc", "alert")).toEqual({ key: "alert", dir: "desc" });
  });
});
