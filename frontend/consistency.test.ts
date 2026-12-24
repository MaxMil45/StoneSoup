import { describe, expect, it } from "vitest";
import { band, chiSquare, interval, nees, neesWords, nisBound, stateWords, verdict } from "./consistency.ts";

// Packed upper triangle (row order) of a diagonal covariance.
const diag = (v: number[]) => {
  const u = Array(21).fill(0);
  [0, 6, 11, 15, 18, 20].forEach((k, i) => (u[k] = v[i]));
  return u;
};
const relative = (actual: number, expected: number) => expect(actual / expected).toBeCloseTo(1, 8);

describe("chiSquare", () => {
  // Reference values from scipy.stats.chi2.ppf(p, dof).
  it.each([
    [0.95, 3, 7.814727903251179],
    [0.95, 30, 43.77297182574219],
    [0.025, 6, 1.2373442457912027],
    [0.975, 6, 14.44937533544792],
    [0.025, 144, 112.67113138037668],
    [0.975, 144, 179.11367821420123],
    [0.5, 1, 0.454936423119572],
    [0.999, 6144, 6492.26344859606],
  ])("quantile %f with %i degrees of freedom", (p, dof, expected) => {
    relative(chiSquare(p, dof), expected);
  });

  it.each([[0, 3], [1, 3], [-0.1, 3], [NaN, 3], [0.5, 0], [0.5, 1.5], [0.5, 65536]])(
    "rejects p=%f dof=%f",
    (p, dof) => expect(() => chiSquare(p, dof)).toThrow(RangeError),
  );
});

describe("interval", () => {
  it("matches the 95% limits quoted for one track", () => {
    const [lo, hi] = interval(1);
    relative(lo, 1.2373442457912027);
    relative(hi, 14.44937533544792);
  });

  it("gives 7.463 as the upper limit for 24 tracks", () => {
    // scipy: chi2.ppf(.975, 144) / 24 = 7.463069925591718
    relative(interval(24)[1], 7.463069925591718);
    expect(interval(24)[1].toFixed(3)).toBe("7.463");
  });

  it("caches by track count", () => {
    expect(interval(5)).toBe(interval(5));
  });
});

describe("nees", () => {
  it("is zero when the estimate equals truth", () => {
    expect(nees([1, 2, 3, 4, 5, 6], [1, 2, 3, 4, 5, 6], diag([1, 1, 1, 1, 1, 1]))).toBe(0);
  });

  it("sums squared standardized errors for a diagonal covariance", () => {
    // e_i / sd_i = 1 for every component, so the score is 6.
    const upper = diag([1, 4, 9, 16, 25, 36]);
    expect(nees([1, 2, 3, 4, 5, 6], [0, 0, 0, 0, 0, 0], upper)).toBeCloseTo(6, 12);
  });

  it("accounts for correlation", () => {
    // Block [[1, .5], [.5, 4]] has inverse (1/3.75) [[4, -.5], [-.5, 1]], so e = (1, 0) scores 4 / 3.75.
    const upper = diag([1, 4, 1, 1, 1, 1]);
    upper[1] = 0.5;
    expect(nees([1, 0, 0, 0, 0, 0], [0, 0, 0, 0, 0, 0], upper)).toBeCloseTo(4 / 3.75, 12);
    // For e = (1, -.25), P^-1 e = (1/3.75) (4 + .125, -.5 - .25) = (1.1, -0.2), so e'P^-1 e = 1.1 + .05 = 1.15.
    expect(nees([1, -0.25, 0, 0, 0, 0], [0, 0, 0, 0, 0, 0], upper)).toBeCloseTo(1.15, 12);
  });

  it("returns NaN for a covariance that is not positive definite", () => {
    expect(nees([1, 0, 0, 0, 0, 0], [0, 0, 0, 0, 0, 0], diag([0, 1, 1, 1, 1, 1]))).toBeNaN();
    const upper = diag([1, 1, 1, 1, 1, 1]);
    upper[1] = 2; // Correlation above one.
    expect(nees([1, 0, 0, 0, 0, 0], [0, 0, 0, 0, 0, 0], upper)).toBeNaN();
  });

  it("gives the same result on repeated calls (shared scratch buffers)", () => {
    const upper = diag([1, 4, 9, 16, 25, 36]);
    const a = nees([1, 2, 3, 4, 5, 6], [0, 0, 0, 0, 0, 0], upper);
    nees([9, 9, 9, 9, 9, 9], [0, 0, 0, 0, 0, 0], diag([2, 2, 2, 2, 2, 2]));
    expect(nees([1, 2, 3, 4, 5, 6], [0, 0, 0, 0, 0, 0], upper)).toBe(a);
  });
});

describe("nisBound", () => {
  it("uses the row's DOF for the single-NIS bound", () => {
    // scipy: chi2.ppf(.95, 2) = 5.991464547107979, chi2.ppf(.95, 3) = 7.814727903251179
    relative(nisBound(2), 5.991464547107979);
    relative(nisBound(3), 7.814727903251179);
  });

  it("is NaN for an unsupported DOF", () => {
    expect(nisBound(0)).toBeNaN();
    expect(nisBound(65536)).toBeNaN();
  });
});

describe("plain-English readouts", () => {
  const row = (value: number, stateDim = 6, truthDim = 6) => ({ nees: value, stateDim, truthDim });
  it("words the three state cases and says nothing for nominal or unscored rows", () => {
    expect(stateWords(1)).toBe("overconfident: measurements fall outside the predicted uncertainty");
    expect(stateWords(2)).toBe("no measurement: predicting");
    expect(stateWords(3)).toBe("no measurement: predicting");
    expect(stateWords(0)).toBe("");
    expect(stateWords(4)).toBe("");
    expect(stateWords(5)).toBe("");
  });
  it("uses the same NEES band as the inspector's numbers", () => {
    for (const dim of [4, 6]) {
      const [lo, hi] = band(row(1, dim, dim));
      expect(neesWords(row(hi * 1.01, dim, dim))).toBe("error larger than the filter believes");
      expect(neesWords(row(lo * 0.99, dim, dim))).toBe("conservative: uncertainty larger than the error");
      expect(neesWords(row(hi, dim, dim))).toBe("");
      expect(neesWords(row(lo, dim, dim))).toBe("");
      expect(neesWords(row((lo + hi) / 2, dim, dim))).toBe("");
    }
  });
  it("says nothing without a comparable score", () => {
    expect(neesWords(row(NaN))).toBe("");
    expect(neesWords(row(99, 6, 4))).toBe("");
  });
});

describe("verdict", () => {
  const dim = 6, [lo, hi] = interval(1);
  const row = (flags: number, nees: number) => ({ flags, nees, stateDim: dim, truthDim: dim });
  it.each([
    [2, hi + 1, true, "Predicting blind", "idle"],
    [3, hi + 1, true, "Predicting blind", "idle"],
    [1, hi + 1, true, "Don't trust this track", "bad"],
    [1, NaN, false, "Don't trust this track", "bad"],
    [0, hi + 1, true, "Wrong, but no alert yet", "warn"],
    [0, hi + 1, false, "Looks consistent", "good"],
    [4, 6, true, "Can't be judged", "idle"],
    [0, lo / 2, true, "Cautious", "good"],
    [0, 6, true, "Looks consistent", "good"],
  ])("flags %i, NEES %f, truth %s: %s", (flags, score, truth, title, tone) => {
    const v = verdict(row(flags, score) as Parameters<typeof verdict>[0], truth);
    expect([v.title, v.tone]).toEqual([title, tone]);
    if (tone !== "idle") expect(v.words).not.toBe("");
  });
});

it("names a cautious filter and a detection the gate turned away", () => {
  const row = { nees: NaN, stateDim: 6, truthDim: 0, dof: 3, limit: Math.fround(chiSquare(0.95, 30) / 10) };
  expect(verdict({ ...row, flags: 0, avg: 0.42 }, false).title).toBe("Too cautious");
  expect(verdict({ ...row, flags: 0, avg: 3 }, false).title).toBe("Looks consistent");
  // Three updates are too few to call.
  expect(verdict({ ...row, flags: 0, avg: 0.1, limit: chiSquare(0.95, 9) / 3 }, false).title).toBe("Looks consistent");
  expect(verdict({ ...row, flags: 2, near: 6.2 }, false).words).toContain("6.2\u03c3");
  expect(verdict({ ...row, flags: 2, near: 45 }, false).title).toBe("Predicting blind");
});
