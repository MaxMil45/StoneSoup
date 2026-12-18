import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { cholesky, chiSquare, nees, nisBound, pivotRatio } from "./consistency.ts";
import { decode, factor } from "./frame.ts";
import { buffer, ss01 } from "./testing.ts";

// tests/test_numeric_contract.py reads the same file, so the producer and the viewer are held to
// the same validity and reference values.
type Fixture = {
  pivotRatio: number;
  states: { name: string; mean: number[]; covariance: number[][]; viewable: boolean; nees: boolean }[];
  tolerance: { factor: number; nis: number; chiSquare: number };
  positionCovariances: { name: string; upper: number[]; valid: boolean; factor: number[] | null }[];
  innovations: { name: string; residual: number[]; covariance: number[][]; valid: boolean; nis: number | null }[];
  chiSquare: { p: number; dof: number; value: number }[];
};
const fixture: Fixture = JSON.parse(
  readFileSync(new URL("../tests/fixtures/numeric_contract.json", import.meta.url), "utf8"),
);
const { tolerance } = fixture;
const close = (actual: number, expected: number, tol: number) =>
  expect(Math.abs(actual - expected)).toBeLessThanOrEqual(tol * Math.max(Math.abs(expected), 1e-300));

describe("position covariance contract", () => {
  it.each(fixture.positionCovariances)("$name", (c) => {
    // The wire holds float32 values, so round first as the decoder would.
    const wire = c.upper.map(Math.fround);
    if (!c.valid) return expect(() => factor(wire)).toThrow("Invalid SS01 state");
    const lower = factor(wire);
    lower.forEach((x, i) => {
      if (c.factor![i] === 0) expect(x).toBe(0);
      else close(x, c.factor![i], tolerance.factor);
    });
  });
});

describe("innovation contract", () => {
  // Factor the innovation covariance directly with the shared cholesky routine and solve Ly = delta.
  const score = (residual: number[], covariance: number[][]) => {
    const n = residual.length;
    const upper = covariance.flatMap((r, i) => r.slice(i));
    const L = cholesky(upper, n);
    if (!L) return NaN;
    const y = new Float64Array(n);
    for (let i = 0; i < n; i++) {
      let v = residual[i];
      for (let k = 0; k < i; k++) v -= L[i * n + k] * y[k];
      y[i] = v / L[i * n + i];
    }
    return y.reduce((s, v) => s + v * v, 0);
  };
  it.each(fixture.innovations)("$name", (c) => {
    const value = score(c.residual, c.covariance);
    if (!c.valid) expect(value).toBeNaN();
    else close(value, c.nis!, tolerance.nis);
  });
});

describe("chi-square contract", () => {
  it.each(fixture.chiSquare)("quantile $p with $dof degrees of freedom", (c) => {
    close(chiSquare(c.p, c.dof), c.value, tolerance.chiSquare);
  });

  it("covers every DOF the producer can write", () => {
    expect(Number.isFinite(nisBound(65535))).toBe(true);
    expect(nisBound(65536)).toBeNaN();
    expect(() => chiSquare(0.95, 65536)).toThrow(RangeError);
  });
});

describe("decode", () => {
  // Packed upper triangle in row order for state [x, vx, y, vy, z, vz].
  const withBlock = (xx: number, xy: number, yy: number) => {
    const upper = Array(21).fill(0);
    [0, 6, 11, 15, 18, 20].forEach((k) => (upper[k] = 1));
    upper[0] = xx; upper[2] = xy; upper[11] = yy;
    return upper;
  };

  it("accepts the east/north block whose float32 pivot used to round to zero", () => {
    const [frame] = [decode(buffer(ss01(0, 0, [{ id: 1, upper: withBlock(0.11, 0.3, 0.81818193) }])))];
    expect(frame.tracks[0].lower[3]).toBeCloseTo(2.1055648e-4, 10);
  });

  it("still rejects the block when the second pivot is negative", () => {
    expect(() => decode(buffer(ss01(0, 0, [{ id: 1, upper: withBlock(0.11, 0.3, 0.8181) }])))).toThrow("Invalid SS01 state");
  });
});

describe("full state contract", () => {
  it("uses the same pivot ratio as the producer", () => expect(pivotRatio).toBe(fixture.pivotRatio));

  // The decoder draws a state when its values are finite and its position block factors. NEES
  // additionally needs the whole 6x6 matrix to pass, and the viewer shows it as unavailable otherwise.
  it.each(fixture.states)("$name", (c) => {
    const upper = c.covariance.flatMap((r, i) => r.slice(i));
    const bytes = () => decode(buffer(ss01(0, 0, [{ id: 1, mean: c.mean, upper }], [[0, 0, 0, 0, 0, 0]])));
    if (!c.viewable) return expect(bytes).toThrow("Invalid SS01 state");
    const frame = bytes();
    expect(Number.isNaN(frame.tracks[0].nees)).toBe(!c.nees);
  });
});
