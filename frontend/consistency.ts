// Factor P = LLᵀ and solve Ly = estimate - truth in binary64.
// Walking the lower triangle by column consumes the packed upper triangle in order.
// A pivot must exceed this fraction of the variance it started from, so a covariance that is
// singular to working precision is refused (the producer's PIVOT_RATIO in monitor.py).
export const pivotRatio = 1e-12;
const L = new Float64Array(36), y = new Float64Array(6);
export function nees(mean: ArrayLike<number>, truth: ArrayLike<number>, upper: ArrayLike<number>) {
  for (let i = 0; i < 6; i++) y[i] = mean[i] - truth[i];
  let next = 0;
  for (let j = 0; j < 6; j++) {
    for (let i = j; i < 6; i++) {
      let x = upper[next++];
      for (let k = 0; k < j; k++) x -= L[i * 6 + k] * L[j * 6 + k];
      if (i === j) {
        if (!(x > pivotRatio * upper[next - 1])) return NaN;
        L[j * 6 + j] = Math.sqrt(x);
        y[j] /= L[j * 6 + j];
      } else {
        L[i * 6 + j] = x / L[j * 6 + j];
        y[i] -= L[i * 6 + j] * y[j];
      }
    }
  }
  return y.reduce((s, v) => s + v * v, 0);
}

// The producer writes the DOF as a uint16, and this routine stays accurate to about 1e-10 there.
export const maxDof = 65535;

export function chiSquare(p: number, dof: number) {
  if (!(p > 0 && p < 1 && Number.isInteger(dof) && dof >= 1 && dof <= maxDof))
    throw RangeError("Invalid chi-square parameters");
  const a = dof / 2;
  // Gamma(a+1) by recurrence down to Gamma(1) or Gamma(1/2).
  let logGamma = dof % 2 ? Math.log(Math.PI) / 2 : 0;
  for (let k = a; k > 0; k--) logGamma += Math.log(k);
  function cdf(x: number) {
    // Positive series for regularized lower gamma P(a, x/2).
    const z = x / 2;
    let term = 1, sum = 1;
    for (let k = 1; term > sum * Number.EPSILON; k++) {
      term *= z / (a + k);
      sum += term;
    }
    return Math.exp(a * Math.log(z) - z - logGamma + Math.log(sum));
  }
  let lo = 0, hi = dof + 16 * Math.sqrt(dof) + 100;
  for (let i = 0; i < 64; i++) {
    const mid = (lo + hi) / 2;
    if (cdf(mid) < p) lo = mid;
    else hi = mid;
  }
  return (lo + hi) / 2;
}

// interval(n) needs 6n DOF, so 1,024 tracks use 6,144 of the range above.
const intervals = new Map<number, number[]>();
export function interval(n: number) {
  if (!intervals.has(n))
    intervals.set(n, [0.025, 0.975].map((p) => chiSquare(p, 6 * n) / n));
  return intervals.get(n)!;
}

// One-sided 95% bound for a single NIS with this row's measurement DOF. NaN when the DOF is
// outside what chiSquare supports, which the inspector shows as a dash.
const nisBounds = new Map<number, number>();
export function nisBound(dof: number) {
  let bound = nisBounds.get(dof);
  if (bound === undefined) {
    try { bound = chiSquare(0.95, dof); } catch { bound = NaN; }
    nisBounds.set(dof, bound);
  }
  return bound;
}
