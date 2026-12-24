// Unpivoted float64 Cholesky rejects a matrix unless every pre-sqrt pivot d_k satisfies
// d_k > pivotRatio * max_i A_ii (the largest diagonal entry of the whole matrix, not of the
// current row). In float64 (eps = 2^-52 ~= 2.22e-16), backward error is O(n * eps * max_i A_ii)
// and forward pivot error reaches O(n * eps * cond * max_i A_ii). For n <= 6 and well-conditioned
// inputs (cond <= 1e3), n * eps * cond <= 1.3e-12; rejecting d_k <= 1e-12 * max_i A_ii catches
// singular and indefinite matrices whose rounding leaves spurious positive pivots while accepting
// valid covariances up to cond ~ 1e8 and well-conditioned matrices at any scale. Must match
// `PIVOT_RATIO` and `_cholesky` in stonesoup_webgpu/monitor.py.
export const pivotRatio = 1e-12;

// True when A / max_i A_ii - pivotRatio * I factors with positive pivots. The pivot test alone can
// pass a singular or indefinite matrix whose rounding leaves one spurious final pivot just above
// the limit. Must match `_shifted_positive_definite` in stonesoup_webgpu/monitor.py.
function shiftedPositiveDefinite(upper: ArrayLike<number>, n: number, maxDiag: number) {
  const W = new Float64Array(n * n);
  let next = 0;
  for (let j = 0; j < n; j++) {
    for (let i = j; i < n; i++) {
      let x = upper[next++] / maxDiag - (i === j ? pivotRatio : 0);
      for (let k = 0; k < j; k++) x -= W[i * n + k] * W[j * n + k];
      if (i === j) {
        if (!(x > 0)) return false;
        W[j * n + j] = Math.sqrt(x);
      } else {
        W[i * n + j] = x / W[j * n + j];
      }
    }
  }
  return true;
}

// Factor a symmetric n x n matrix from its packed row-order upper triangle into a row-major
// lower triangle L in binary64, returning null if any entry is non-finite or any pre-sqrt pivot
// d_k fails d_k > pivotRatio * max_i A_ii.
export function cholesky(upper: ArrayLike<number>, n: number, L = new Float64Array(n * n)) {
  const len = (n * (n + 1)) / 2;
  if (n <= 0 || upper.length < len) return null;
  for (let i = 0; i < len; i++) {
    if (!Number.isFinite(upper[i])) return null;
  }
  let maxDiag = -Infinity;
  for (let j = 0, idx = 0; j < n; idx += n - j, j++) {
    if (upper[idx] > maxDiag) maxDiag = upper[idx];
  }
  if (!(maxDiag > 0 && Number.isFinite(maxDiag))) return null;
  if (!shiftedPositiveDefinite(upper, n, maxDiag)) return null;
  const limit = pivotRatio * maxDiag;
  let next = 0;
  for (let j = 0; j < n; j++) {
    for (let i = j; i < n; i++) {
      let x = upper[next++];
      for (let k = 0; k < j; k++) x -= L[i * n + k] * L[j * n + k];
      if (i === j) {
        if (!(x > limit && Number.isFinite(x))) return null;
        L[j * n + j] = Math.sqrt(x);
      } else {
        const v = x / L[j * n + j];
        if (!Number.isFinite(v)) return null;
        L[i * n + j] = v;
      }
    }
  }
  return L;
}

const L6 = new Float64Array(36), y6 = new Float64Array(6);
export function nees(mean: ArrayLike<number>, truth: ArrayLike<number>, upper: ArrayLike<number>, n=6) {
  if(n===4) upper=[0,1,2,3,6,7,8,11,12,15].map(i=>upper[i]);
  if (!cholesky(upper, n, L6)) return NaN;
  for (let i = 0; i < n; i++) {
    let v = mean[i] - truth[i];
    if (!Number.isFinite(v)) return NaN;
    for (let k = 0; k < i; k++) v -= L6[i * n + k] * y6[k];
    y6[i] = v / L6[i * n + i];
  }
  let sum = 0;
  for (let i = 0; i < n; i++) sum += y6[i] * y6[i];
  return Number.isFinite(sum) ? sum : NaN;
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
export function interval(n: number, total = 6*n) {
  const key = total * 2048 + n;
  if (!intervals.has(key))
    intervals.set(key, [0.025, 0.975].map(p=>chiSquare(p,total)/n));
  return intervals.get(key)!;
}

type Score = {nees:number;stateDim:number;truthDim:number};
export function band(t:Score) {
  return t.stateDim===t.truthDim ? interval(1,t.stateDim) : [NaN,NaN];
}
export function ensemble(rows:Score[], truth?:readonly unknown[]) {
  let count=0,total=0,sum=0;
  rows.forEach((t,i)=>{
    if(!truth?.[i] || t.truthDim!==t.stateDim)return;
    count++;total+=t.stateDim;sum+=t.nees;
  });
  return {count,total,mean:sum/count,bounds:count?interval(count,total):[NaN,NaN]};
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

// Plain-English readouts that sit beside the numbers. They use the same flags and the same NEES band as the
// inspector's numbers, so the words and the numbers cannot disagree. Coasting takes precedence, as in the
// state line, and a nominal or unscored track has no words.
export function stateWords(flags: number) {
  if (flags & 2) return "no measurement: predicting";
  if (flags & 4) return "";
  return flags & 1 ? "overconfident: measurements fall outside the predicted uncertainty" : "";
}

export function neesWords(t: Score) {
  const [lo, hi] = band(t);
  if (!Number.isFinite(t.nees) || !Number.isFinite(hi)) return "";
  if (t.nees > hi) return "error larger than the filter believes";
  return t.nees < lo ? "conservative: uncertainty larger than the error" : "";
}

function explanation(code = 0) {
  if (code === 1 || code === 2) {
    const side = code === 1 ? "left" : "right";
    return `The target may be turning ${side} as its course bends and six misses in a row fall to the ${side}.`;
  }
  if (code === 3) return "A sensor offset is likely because at least three tracks on different courses shifted together.";
  if (code === 4) return "Noise may be set too low because the misses spread much wider than expected in both horizontal directions.";
  return "The cause is unclear from the available measurements.";
}

// The headline over those words: can this track's uncertainty be trusted right now? Same flags and band again.
export type Verdict = { tone: "bad" | "warn" | "good" | "idle"; title: string; words: string };
export function verdict(t: Score & { flags: number; cause?: number }, truth: boolean): Verdict {
  const words = [stateWords(t.flags), truth ? neesWords(t) : ""].filter(Boolean).join("\n");
  if (t.flags & 2) return { tone: "idle", title: "Predicting blind", words };
  if (t.flags & 1) return { tone: "bad", title: "Don't trust this track", words: words + "\n" + explanation(t.cause) };
  if (truth && t.nees > band(t)[1]) return { tone: "warn", title: "Wrong, but no alert yet", words };
  if (t.flags & 4) return { tone: "idle", title: "Can't be judged", words: words || "this update has no usable measurement score" };
  if (truth && t.nees < band(t)[0]) return { tone: "good", title: "Cautious", words };
  return { tone: "good", title: "Looks consistent", words: "measurements land where the filter expects them" };
}
