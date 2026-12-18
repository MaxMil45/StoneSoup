import { describe, expect, it } from "vitest";
import { filterSampleNames } from "./samples.ts";

describe("filterSampleNames", () => {
  const options = ["", "turn.ssr", "radar.ssr", "compare.ssr"];

  it("keeps all samples when bundled list is undefined", () => {
    const res = filterSampleNames(options, undefined);
    expect(res.showMenu).toBe(true);
    expect([...res.keep]).toEqual(["turn.ssr", "radar.ssr", "compare.ssr"]);
  });

  it("hides the samples menu when no samples are bundled (wheel build)", () => {
    const res = filterSampleNames(options, []);
    expect(res.showMenu).toBe(false);
    expect(res.keep.size).toBe(0);
  });

  it("keeps only samples present in the bundled list", () => {
    const res = filterSampleNames(options, ["compare.ssr"]);
    expect(res.showMenu).toBe(true);
    expect([...res.keep]).toEqual(["compare.ssr"]);
  });
});
