import { describe, expect, it } from "vitest";
import { ellipse2d } from "./ellipse.ts";
import { ViewerController, type ControllerHooks, type ViewerRenderer } from "./controller.ts";
import { decode, factor } from "./frame.ts";
import { csv, type Frame, HistoryBuffer } from "./history.ts";
import { state as templateState } from "./state.ts";
import { buffer, ss01 } from "./testing.ts";

describe("Canvas 2D rotated-ellipse east/north marginal", () => {
  it("preserves a small axis when the trace rounds to the large eigenvalue", () => {
    expect(ellipse2d([1e20, 0, 0, 4, 0, 1]).minor).toBe(2);
  });

  it("matches the 3D WebGPU Cholesky factor on a correlated rotated ellipse fixture", () => {
    // East/North block [[100, 60], [60, 64]] (correlation 0.75), independent Up variance 25.
    const cov = [100, 60, 0, 64, 0, 25];
    const [lx, ly, , lu] = factor(cov);
    // Reconstruct the 2x2 marginal C = L_2x2 * L_2x2^T used by the WebGPU shader.
    const c00 = lx * lx;
    const c01 = lx * ly;
    const c11 = ly * ly + lu * lu;

    const e = ellipse2d(cov);
    // Reconstruct C from eigendecomposition R * diag(major^2, minor^2) * R^T.
    const cos = Math.cos(e.angle),
      sin = Math.sin(e.angle);
    const l1 = e.major * e.major,
      l2 = e.minor * e.minor;
    const r00 = cos * cos * l1 + sin * sin * l2;
    const r01 = cos * sin * (l1 - l2);
    const r11 = sin * sin * l1 + cos * cos * l2;

    expect(r00).toBeCloseTo(c00, 9);
    expect(r01).toBeCloseTo(c01, 9);
    expect(r11).toBeCloseTo(c11, 9);
    expect(e.major).toBeGreaterThan(e.minor);
    expect(e.angle).toBeGreaterThan(0);
    expect(e.angle).toBeLessThan(Math.PI / 2);
  });

  it("handles axis-aligned, isotropic and negative cross-covariance ellipses", () => {
    const iso = ellipse2d([16, 0, 0, 16, 0, 1]);
    expect(iso.major).toBeCloseTo(4, 12);
    expect(iso.minor).toBeCloseTo(4, 12);

    const neg = ellipse2d([100, -60, 0, 64, 0, 1]);
    expect(neg.angle).toBeLessThan(0);
    expect(neg.major * neg.minor).toBeCloseTo(Math.sqrt(100 * 64 - 3600), 9);
  });
});

describe("renderer fallback preserves selection, scores and CSV", () => {
  it("keeps selected ID, NEES/NIS/ANIS and exported CSV identical when swapping renderers live", () => {
    const history = new HistoryBuffer();
    const state = { ...templateState, peaks: [] as number[], liveMetadata: {}, fileMetadata: {} };
    const frame = decode(
      buffer(
        ss01(
          0,
          0,
          [
            { id: 1, mean: [10, 1, 20, 2, 0, 0], nis: 1.5, avg: 1.5, limit: 7.81 },
            { id: 2, mean: [30, 0, 40, 0, 5, 0], nis: 2.5, avg: 2.5, limit: 7.81 },
          ],
          [
            [11, 1, 20, 2, 0, 0],
            [30, 0, 41, 0, 5, 0],
          ],
        ),
      ),
    );
    history.frames = [frame];
    state.recorded = true;
    state.selected = 2;

    const drawsA: Frame[] = [];
    const drawsB: Frame[] = [];
    let scheduled: ((now: number) => void) | undefined;
    const rendererA: ViewerRenderer = { render: (f) => f && drawsA.push(f) };
    const rendererB: ViewerRenderer = { render: (f) => f && drawsB.push(f) };

    const hooks: ControllerHooks = {
      history,
      state,
      connect: () => {},
      inspect: () => {},
      playback: () => {},
      fit: () => {},
      reset: () => {},
      isDemo: () => false,
      baseScale: () => 1,
      nameOf: (id) => `T-0${id}`,
      setText: () => {},
      setHtml: () => {},
      setDisabled: () => {},
      showFailure: () => {},
      schedule: (cb) => {
        scheduled = cb;
      },
      now: () => 0,
      setTimeout: () => 1,
      clearTimeout: () => {},
    };

    const controller = new ViewerController(rendererA, hooks);
    controller.start();
    scheduled?.(16);
    const csvBefore = csv(history.frames, state.selected);

    // Simulate WebGPU device loss swapping live to Canvas 2D fallback.
    controller.setRenderer(rendererB);
    scheduled?.(32);

    expect(state.selected).toBe(2);
    expect(drawsA).toHaveLength(1);
    expect(drawsB).toHaveLength(1);
    expect(drawsB[0].tracks[1].nees).toBe(drawsA[0].tracks[1].nees);
    expect(csv(history.frames, state.selected)).toBe(csvBefore);
  });
});
