import * as fc from "fast-check";
import { describe, expect, it } from "vitest";
import { decode, openSession } from "./frame.ts";
import { buffer, join, paired, sceneBytes, ss01, ssp1, ssr1, ssr2 } from "./testing.ts";

const scoreArb = fc.oneof(
  fc.constant(Number.NaN),
  fc.constant(Number.POSITIVE_INFINITY),
  fc.constant(Number.NEGATIVE_INFINITY),
  fc.float({ min: -1e5, max: 1e5, noNaN: true, noDefaultInfinity: true }),
);

describe("codec property tests", () => {
  it("never hangs or throws unexpected errors on arbitrary random buffers", () => {
    fc.assert(
      fc.property(fc.uint8Array({ minLength: 0, maxLength: 1024 }), (bytes) => {
        const ab = buffer(bytes);
        try {
          const frame = decode(ab);
          expect(frame.tracks.length).toBeLessThanOrEqual(1024);
          expect(Number.isFinite(frame.time)).toBe(true);
        } catch (err) {
          expect(err).toBeInstanceOf(Error);
        }
        try {
          const session = openSession(ab);
          expect(session.frames.length).toBeGreaterThan(0);
          expect(session.frames.length).toBeLessThanOrEqual(1600);
        } catch (err) {
          expect(err).toBeInstanceOf(Error);
        }
      }),
      { numRuns: 200 },
    );
  });

  it("handles every truncation of SS01 + truth + SM01 according to legacy length semantics", () => {
    const n = 2;
    const bareSize = 16 + 128 * n;
    const truthSize = bareSize + 24 * n;
    const full = join(
      ss01(3, 0.25, [{ id: 1 }, { id: 2 }], [[0, 0, 0, 0, 0, 0], Array(6).fill(NaN)]),
      sceneBytes([12, 2, 1, 0, 0]),
    );
    fc.assert(
      fc.property(fc.integer({ min: 0, max: full.byteLength }), (cut) => {
        const sliced = buffer(full.subarray(0, cut));
        if (cut === full.byteLength) {
          const f = decode(sliced);
          expect(f.tracks).toHaveLength(n);
          expect(f.truth).toHaveLength(n);
          expect(f.scene).toBeDefined();
        } else if (cut === truthSize) {
          // Legal legacy truncation: SS01 + truth without SM01.
          const f = decode(sliced);
          expect(f.tracks).toHaveLength(n);
          expect(f.truth).toHaveLength(n);
          expect(f.scene).toBeUndefined();
        } else if (cut === bareSize) {
          // Legal legacy truncation: bare SS01 without truth or SM01.
          const f = decode(sliced);
          expect(f.tracks).toHaveLength(n);
          expect(f.truth).toBeUndefined();
          expect(f.scene).toBeUndefined();
        } else {
          expect(() => decode(sliced)).toThrow(Error);
        }
      }),
      { numRuns: 150 },
    );
  });

  it("handles truncations of paired, SSP1, SSR1 and SSR2 containers safely", () => {
    const bare = ss01(0, 0, [{ id: 1 }]);
    const pairBytes = paired(0, 0, [{ id: 1 }], [[0, 0, 0, 0, 0, 0]]);
    const sspBytes = ssp1(bare, ss01(0, 0, [{ id: 2 }]));
    const ssr1Bytes = ssr1([bare, ss01(1, 0.05, [{ id: 1 }])]);
    const ssr2Bytes = ssr2({ scenario: "prop" }, [bare]);

    fc.assert(
      fc.property(fc.integer({ min: 0, max: pairBytes.byteLength - 1 }), (cut) => {
        const sliced = buffer(pairBytes.subarray(0, cut));
        if (cut === bare.byteLength) {
          // Truncating a paired EKF/UKF frame to S produces a valid bare single EKF SS01 frame.
          const f = decode(sliced);
          expect(f.sigma).toBeUndefined();
          expect(f.truth).toBeUndefined();
          expect(f.tracks).toHaveLength(1);
        } else if (cut === bare.byteLength + 24) {
          // Truncating a 1-track paired frame to S + 24 hits the documented legacy length
          // ambiguity: the first 24 bytes of the UKF frame parse as a 1-row truth suffix.
          const f = decode(sliced);
          expect(f.sigma).toBeUndefined();
          expect(f.truth).toHaveLength(1);
          expect(f.scene).toBeUndefined();
        } else {
          expect(() => decode(sliced)).toThrow(Error);
        }
      }),
      { numRuns: 320 },
    );

    fc.assert(
      fc.property(fc.integer({ min: 0, max: sspBytes.byteLength - 1 }), (cut) => {
        expect(() => decode(buffer(sspBytes.subarray(0, cut)))).toThrow(Error);
      }),
      { numRuns: 100 },
    );

    fc.assert(
      fc.property(fc.integer({ min: 0, max: ssr1Bytes.byteLength - 1 }), (cut) => {
        const sliced = buffer(ssr1Bytes.subarray(0, cut));
        if (cut === 4 + 4 + bare.byteLength) {
          // Truncating right after the first complete frame is a valid 1-frame SSR1 recording.
          expect(openSession(sliced).frames).toHaveLength(1);
        } else {
          expect(() => openSession(sliced)).toThrow(Error);
        }
      }),
      { numRuns: 120 },
    );

    fc.assert(
      fc.property(fc.integer({ min: 0, max: ssr2Bytes.byteLength - 1 }), (cut) => {
        expect(() => openSession(buffer(ssr2Bytes.subarray(0, cut)))).toThrow(Error);
      }),
      { numRuns: 100 },
    );
  });

  it("enforces bit 2 <=> three NaN scores and scored rows <=> three finite scores", () => {
    fc.assert(
      fc.property(
        fc.integer({ min: 0, max: 255 }),
        scoreArb,
        scoreArb,
        scoreArb,
        (flags, nis, avg, limit) => {
          const bytes = ss01(0, 0, [{ id: 1, flags, nis, avg, limit }]);
          const unscored = (flags & 4) !== 0;
          const valid = unscored
            ? Number.isNaN(nis) && Number.isNaN(avg) && Number.isNaN(limit)
            : Number.isFinite(nis) && Number.isFinite(avg) && Number.isFinite(limit);
          if (valid) {
            const f = decode(buffer(bytes));
            expect(f.tracks[0].flags).toBe(flags);
          } else {
            expect(() => decode(buffer(bytes))).toThrow("Invalid SS01 state");
          }
        },
      ),
      { numRuns: 250 },
    );
  });
});
