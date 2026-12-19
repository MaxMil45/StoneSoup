import { describe, expect, it } from "vitest";
import { filterName } from "./filters.ts";

describe("filterName", () => {
  it("names the built-in codes", () => {
    expect([0, 1, 2, 3].map((t) => filterName(t))).toEqual(["GENERIC", "EKF", "UKF", "PARTICLE"]);
  });
  it("falls back to FILTER n for an unknown code", () => {
    expect(filterName(9)).toBe("FILTER 9");
  });
  it("lets metadata name any code and ignores malformed labels", () => {
    expect(filterName(3, { 3: "Bootstrap PF" })).toBe("Bootstrap PF");
    expect(filterName(7, { 7: "Custom" })).toBe("Custom");
    for (const bad of [undefined, null, [], "x", { 3: 5 }, { 3: "" }]) expect(filterName(3, bad)).toBe("PARTICLE");
  });
});
