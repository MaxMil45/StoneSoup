import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { decode, eigen, factor, openSession, saveSession } from "./frame.ts";
import { buffer, join, paired, sceneBytes, ss01, ssp1, ssr1, ssr2, truthBytes, type Row } from "./testing.ts";

const rows = (n: number, extra: Partial<Row> = {}): Row[] =>
  Array.from({ length: n }, (_, i) => ({ id: i + 1, ...extra }));
const sample = (name: string) => buffer(readFileSync(new URL(`../examples/${name}`, import.meta.url)));
const invalid = (bytes: Uint8Array) => () => decode(buffer(bytes));

describe("factor", () => {
  it("returns the Cholesky factor of a 3x3 position covariance", () => {
    // Covariance entries are [xx, xy, xz, yy, yz, zz].
    expect(factor([4, 0, 0, 9, 0, 16])).toEqual([2, 0, 0, 3, 0, 4]);
    const [x, y, z, u, v, w] = factor([4, 2, 1, 5, 1.5, 6]);
    // Reassemble L Lᵀ.
    expect(x * x).toBeCloseTo(4, 5);
    expect(x * y).toBeCloseTo(2, 5);
    expect(x * z).toBeCloseTo(1, 5);
    expect(y * y + u * u).toBeCloseTo(5, 5);
    expect(y * z + u * v).toBeCloseTo(1.5, 5);
    expect(z * z + v * v + w * w).toBeCloseTo(6, 5);
  });

  it("rejects a covariance that is not positive definite", () => {
    expect(() => factor([0, 0, 0, 1, 0, 1])).toThrow("Invalid SS01 state");
    expect(() => factor([1, 0, 0, 0, 0, 1])).toThrow("Invalid SS01 state");
    expect(() => factor([1, 2, 0, 1, 0, 1])).toThrow("Invalid SS01 state");
  });
});

describe("eigen", () => {
  it("returns the diagonal of a diagonal matrix", () => {
    const values = eigen([1, 0, 0, 2, 0, 3]).sort((a, b) => a - b);
    [1, 2, 3].forEach((v, i) => expect(values[i]).toBeCloseTo(v, 12));
    expect(eigen([5, 0, 0, 5, 0, 5])).toEqual([5, 5, 5]);
  });

  it("finds the eigenvalues of a 2x2 block", () => {
    // [[2, 1], [1, 2]] has eigenvalues 1 and 3. The z axis adds 5.
    const values = eigen([2, 1, 0, 2, 0, 5]).sort((a, b) => a - b);
    [1, 3, 5].forEach((v, i) => expect(values[i]).toBeCloseTo(v, 10));
  });
});

describe("decode SS01", () => {
  it("reads a single frame", () => {
    const f = decode(buffer(ss01(7, 1.5, [
      { id: 3, flags: 1, dof: 3, mean: [1, 2, 3, 4, 5, 6], sd: [2, 1, 3, 1, 4, 1], nis: 2, avg: 3, limit: 4 },
      { id: 9 },
    ])));
    expect(f.seq).toBe(7);
    expect(f.time).toBe(1.5);
    expect(f.tracks).toBe(f.ekf);
    expect(f.sigma).toBeUndefined();
    expect(f.truth).toBeUndefined();
    const [t] = f.tracks;
    expect([t.id, t.type, t.flags, t.dof]).toEqual([3, 1, 1, 3]);
    expect([...t.mean]).toEqual([1, 2, 3, 4, 5, 6]);
    expect([t.nis, t.avg, t.limit]).toEqual([2, 3, 4]);
    expect(t.cov).toEqual([4, 0, 0, 9, 0, 16]); // Rows and columns 0, 2 and 4.
    expect(t.lower).toEqual([2, 0, 0, 3, 0, 4]);
    expect(t.nees).toBeNaN();
    expect(f.tracks[1].id).toBe(9);
  });

  it("reads an empty frame", () => {
    const f = decode(buffer(ss01(0, 0, [])));
    expect(f.tracks).toEqual([]);
  });

  it("reads a single frame with a truth suffix, leaving unmatched rows undefined", () => {
    const n = 2;
    const bytes = ss01(0, 0, [
      { id: 1, mean: [1, 0, 2, 0, 3, 0], sd: [1, 1, 1, 1, 1, 1] },
      { id: 2 },
    ], [[0, 0, 0, 0, 0, 0], Array(6).fill(NaN)]);
    expect(bytes.length).toBe(16 + 152 * n);
    const f = decode(buffer(bytes));
    expect(f.truth![1]).toBeUndefined();
    expect([...f.truth![0]!]).toEqual([0, 0, 0, 0, 0, 0]);
    expect(f.tracks[0].nees).toBeCloseTo(14, 10); // 1² + 0² + 2² + 0² + 3² + 0², unit variances
    expect(f.tracks[1].nees).toBeNaN();
  });

  it("computes NEES from the supplied truth", () => {
    const f = decode(buffer(ss01(0, 0,
      [{ id: 1, mean: [1, 2, 3, 4, 5, 6], sd: [1, 2, 3, 4, 5, 6] }],
      [[0, 0, 0, 0, 0, 0]])));
    expect(f.tracks[0].nees).toBeCloseTo(6, 10);
  });

  it("rejects truth rows that are only partly finite", () => {
    expect(invalid(ss01(0, 0, [{ id: 1 }], [[0, 0, 0, NaN, 0, 0]]))).toThrow("Invalid ground truth");
  });

  it("reads a 25-track paired frame as 7,032 bytes", () => {
    const truth = Array.from({ length: 25 }, (_, i) => [(i + 1) * 10, 1, (i + 1) * 20, 2, 300, 0]) // The default mean of row id i + 1;
    const bytes = paired(4, 0.2, rows(25), truth);
    expect(bytes.length).toBe(7032);
    const ekf = decode(buffer(bytes));
    expect(ekf.ekf).toHaveLength(25);
    expect(ekf.sigma).toHaveLength(25);
    expect(ekf.tracks).toBe(ekf.ekf);
    expect(ekf.ekf.every((t) => t.type === 1) && ekf.sigma!.every((t) => t.type === 2)).toBe(true);
    expect(ekf.truth).toHaveLength(25);
    expect(ekf.tracks[0].nees).toBeCloseTo(0, 10);
    const ukf = decode(buffer(bytes), true);
    expect(ukf.tracks).toBe(ukf.sigma);
    expect(ukf.sigma![3].nees).toBeCloseTo(0, 10);
  });

  it("rejects paired frames whose filters disagree", () => {
    const truth = truthBytes([Array(6).fill(0), Array(6).fill(0)]);
    const pair = (second: Uint8Array) => new Uint8Array([...ss01(0, 0, rows(2)), ...second, ...truth]);
    expect(() => decode(buffer(pair(ss01(0, 0, rows(2, { type: 2 })))))).not.toThrow();
    expect(invalid(pair(ss01(0, 0, rows(2, { type: 1 }))))).toThrow("Unmatched filter frames");
    expect(invalid(pair(ss01(1, 0, rows(2, { type: 2 }))))).toThrow("Unmatched filter frames");
    expect(invalid(pair(ss01(0, 0.5, rows(2, { type: 2 }))))).toThrow("Unmatched filter frames");
    expect(invalid(pair(ss01(0, 0, [{ id: 1, type: 2 }, { id: 5, type: 2 }])))).toThrow("Unmatched filter frames");
  });

  it.each([
    ["short header", new Uint8Array(8)],
    ["wrong magic", (() => { const b = ss01(0, 0, rows(1)); b[0] = 88; return b; })()],
    ["truncated rows", ss01(0, 0, rows(2)).subarray(0, 16 + 128 + 10)],
    ["trailing bytes", new Uint8Array([...ss01(0, 0, rows(1)), 0])],
  ])("rejects %s", (_, bytes) => expect(invalid(bytes)).toThrow());

  it("rejects more than 1,024 tracks", () => {
    const h = ss01(0, 0, []);
    new DataView(h.buffer).setUint32(8, 1025, true);
    expect(invalid(new Uint8Array([...h, ...new Uint8Array(128 * 1025)]))).toThrow("Invalid frame size");
  });

  it("accepts NaN scores only on a row flagged as having no score", () => {
    const blank = { nis: NaN, avg: NaN, limit: NaN };
    const f = decode(buffer(ss01(0, 0, [{ id: 1, flags: 4, ...blank }, { id: 2 }])));
    expect(f.tracks[0].flags).toBe(4);
    expect([f.tracks[0].nis, f.tracks[0].avg, f.tracks[0].limit].every(Number.isNaN)).toBe(true);
    expect(f.tracks[1].nis).toBe(1);
    // A coasting row can also have no score (flags 6).
    expect(() => decode(buffer(ss01(0, 0, [{ id: 1, flags: 6, ...blank }])))).not.toThrow();
    // Bit 2 requires all three scores to be NaN (never finite or infinite) and does not excuse NaN elsewhere.
    expect(invalid(ss01(0, 0, [{ id: 1, flags: 0, ...blank }]))).toThrow("Invalid SS01 state");
    expect(invalid(ss01(0, 0, [{ id: 1, flags: 4, nis: 1, avg: 1, limit: 7.8 }]))).toThrow("Invalid SS01 state");
    expect(invalid(ss01(0, 0, [{ id: 1, flags: 4, nis: NaN, avg: 1, limit: NaN }]))).toThrow("Invalid SS01 state");
    expect(invalid(ss01(0, 0, [{ id: 1, flags: 4, nis: Infinity, avg: NaN, limit: NaN }]))).toThrow("Invalid SS01 state");
    expect(invalid(ss01(0, 0, [{ id: 1, flags: 4, ...blank, mean: [NaN, 0, 0, 0, 0, 0] }]))).toThrow("Invalid SS01 state");
    expect(invalid(ss01(0, 0, [{ id: 1, flags: 4, ...blank, sd: [1, 1, 0, 1, 1, 1] }]))).toThrow("Invalid SS01 state");
  });

  it("rejects duplicate ids, non-finite values and non-positive-definite covariance", () => {
    expect(invalid(ss01(0, 0, [{ id: 1 }, { id: 1 }]))).toThrow("Invalid SS01 state");
    expect(invalid(ss01(0, 0, [{ id: 1, nis: NaN }]))).toThrow("Invalid SS01 state");
    expect(invalid(ss01(0, 0, [{ id: 1, mean: [Infinity, 0, 0, 0, 0, 0] }]))).toThrow("Invalid SS01 state");
    expect(invalid(ss01(Number.NaN, NaN, []))).toThrow("Invalid SS01 state");
    expect(invalid(ss01(0, 0, [{ id: 1, sd: [1, 1, 0, 1, 1, 1] }]))).toThrow("Invalid SS01 state");
    // Rows and columns 0, 2 and 4 feed the renderer, so all three must be positive.
    expect(invalid(ss01(0, 0, [{ id: 1, sd: [1, 1, 1, 1, 0, 1] }]))).toThrow("Invalid SS01 state");
  });
});

describe("SM01 scene trailer", () => {
  const truth = [[0, 0, 0, 0, 0, 0], Array(6).fill(NaN)];
  const framed = (values: number[], magic?: string) =>
    join(ss01(3, 0.15, rows(2), truth), sceneBytes(values, magic));

  it("reads the trailer after the truth rows", () => {
    const f = decode(buffer(framed([103.5, 3.5, 1, 0, 2])));
    expect(f.scene).toEqual({ gospa: 103.5, localisation: 3.5, missed: 1, false: 0, switches: 2 });
    expect(f.truth![1]).toBeUndefined();
    expect(decode(buffer(ss01(3, 0.15, rows(2), truth))).scene).toBeUndefined();
  });

  it("reads a trailer on a frame with no tracks", () => {
    const f = decode(buffer(join(ss01(0, 0, []), sceneBytes([100, 0, 1, 0, 0]))));
    expect(f.tracks).toHaveLength(0);
    expect(f.scene!.missed).toBe(1);
  });

  it("rejects a bad magic, negative or fractional values and a trailer without truth", () => {
    expect(invalid(framed([1, 0, 0, 0, 0], "SM02"))).toThrow("Invalid scene trailer");
    expect(invalid(framed([-1, 0, 0, 0, 0]))).toThrow("Invalid scene trailer");
    expect(invalid(framed([NaN, 0, 0, 0, 0]))).toThrow("Invalid scene trailer");
    expect(invalid(framed([1, 0, 0.5, 0, 0]))).toThrow("Invalid scene trailer");
    expect(invalid(join(ss01(0, 0, rows(2)), sceneBytes([1, 0, 0, 0, 0])))).toThrow("Invalid frame size");
  });

  it("keeps each tracker's trailer in SSP1", () => {
    const a = framed([10, 0, 0, 0, 0]);
    const f = decode(buffer(ssp1(a, ss01(3, 0.15, []))));
    expect(f.scene!.gospa).toBe(10);
    expect(f.pair![1].scene).toBeUndefined();
    expect(decode(buffer(ssp1(a, ss01(3, 0.15, []))), true).scene).toBeUndefined();
  });

  it("survives an SSR2 round trip unchanged", async () => {
    const f = decode(buffer(framed([7, 1, 2, 3, 4])));
    const { frames } = openSession(await saveSession([f], {}, "file").arrayBuffer());
    expect(frames[0].scene).toEqual(f.scene);
  });
});

describe("decode SSP1", () => {
  const a = ss01(5, 0.25, rows(3), [[0, 0, 0, 0, 0, 0], Array(6).fill(NaN), [1, 0, 1, 0, 1, 0]]);
  const b = ss01(5, 0.25, [{ id: 7 }, { id: 8 }]);

  it("reads trackers with different track counts", () => {
    const f = decode(buffer(ssp1(a, b)));
    expect(f.pair).toHaveLength(2);
    expect(f.pair![0].tracks).toHaveLength(3);
    expect(f.pair![1].tracks).toHaveLength(2);
    expect(f.tracks).toBe(f.pair![0].tracks);
    expect(f.truth![1]).toBeUndefined();
    expect(f.pair![1].truth).toBeUndefined();
    expect(f.seq).toBe(5);
  });

  it("selects tracker B with the second argument", () => {
    const f = decode(buffer(ssp1(a, b)), true);
    expect(f.tracks.map((t) => t.id)).toEqual([7, 8]);
    expect(f.pair![0].tracks.map((t) => t.id)).toEqual([1, 2, 3]);
  });

  it("accepts empty trackers", () => {
    const f = decode(buffer(ssp1(ss01(0, 0, []), ss01(0, 0, []))));
    expect(f.pair!.map((p) => p.tracks.length)).toEqual([0, 0]);
  });

  it("rejects bad lengths and unmatched sequence or time", () => {
    const bytes = ssp1(a, b);
    expect(invalid(bytes.subarray(0, bytes.length - 1))).toThrow("Invalid SSP1 lengths");
    expect(invalid(new Uint8Array([...bytes, 0]))).toThrow("Invalid SSP1 lengths");
    expect(invalid(ssp1(a, ss01(6, 0.25, [])))).toThrow("Unmatched tracker frames");
    expect(invalid(ssp1(a, ss01(5, 0.3, [])))).toThrow("Unmatched tracker frames");
    expect(invalid(new TextEncoder().encode("SSP1"))).toThrow();
  });

  it("does not take a paired EKF/UKF frame inside SSP1", () => {
    const inner = paired(0, 0, rows(1), [[0, 0, 0, 0, 0, 0]]);
    expect(invalid(ssp1(inner, ss01(0, 0, [])))).toThrow("Invalid frame size");
  });
});

describe("sessions", () => {
  const frames = () => [
    decode(buffer(ss01(0, 0, rows(2)))),
    decode(buffer(paired(1, 0.05, rows(2), [Array(6).fill(0), Array(6).fill(0)]))),
    decode(buffer(ssp1(ss01(2, 0.1, rows(1)), ss01(2, 0.1, rows(3))))),
  ];

  it("round trips frames and metadata through SSR2", async () => {
    const input = frames();
    const blob = saveSession(input, { scenario: "unit", filters: ["a", "b"] }, "file");
    const { frames: out, metadata } = openSession(await blob.arrayBuffer());
    expect(out).toHaveLength(3);
    out.forEach((f, i) => expect(new Uint8Array(f.raw)).toEqual(new Uint8Array(input[i].raw)));
    expect(out[2].pair).toBeDefined();
    expect(metadata).toMatchObject({ scenario: "unit", filters: ["a", "b"], frame_count: 3, source: "file" });
    expect(Number.isNaN(Date.parse(metadata.saved_at as string))).toBe(false);
  });

  it("opens SSR2 with the UKF selected", async () => {
    const blob = saveSession(frames().slice(1, 2), {}, "live");
    const { frames: out } = openSession(await blob.arrayBuffer(), true);
    expect(out[0].tracks).toBe(out[0].sigma);
  });

  it("opens SSR1, which has no metadata", () => {
    const { frames: out, metadata } = openSession(buffer(ssr1([ss01(0, 0, rows(1)), ss01(1, 0.05, rows(1))])));
    expect(out.map((f) => f.seq)).toEqual([0, 1]);
    expect(metadata).toEqual({});
  });

  it("rejects an empty or oversized save", () => {
    expect(() => saveSession([], {}, "file")).toThrow("Invalid recording size");
    expect(() => saveSession(frames(), { text: "x".repeat(65 * 1024) }, "file")).toThrow("Metadata exceeds 64 KiB");
    const huge = { raw: new ArrayBuffer(33 * 1024 * 1024) } as unknown as ReturnType<typeof decode>;
    expect(() => saveSession([huge], {}, "file")).toThrow("32 MiB");
  });

  it("rejects too many frames", () => {
    const one = decode(buffer(ss01(0, 0, [])));
    expect(() => saveSession(Array(1601).fill(one), {}, "file")).toThrow("Invalid recording size");
    const messages = Array.from({ length: 1601 }, () => ss01(0, 0, []));
    expect(() => openSession(buffer(ssr1(messages)))).toThrow("Invalid recording length");
    expect(openSession(buffer(ssr1(messages.slice(0, 1600)))).frames).toHaveLength(1600);
  });

  it("rejects malformed recordings", () => {
    const good = ssr1([ss01(0, 0, rows(1))]);
    expect(() => openSession(new ArrayBuffer(4))).toThrow("Invalid recording size");
    expect(() => openSession(buffer(new Uint8Array([...new TextEncoder().encode("XXXX"), 0, 0, 0, 0, 0])))).toThrow("Invalid recording");
    expect(() => openSession(buffer(good.subarray(0, good.length - 5)))).toThrow("Invalid recording length");
    expect(() => openSession(buffer(new Uint8Array([...good, 1, 0])))).toThrow("Missing frame length");
    expect(() => openSession(new ArrayBuffer(32 * 1024 * 1024 + 1))).toThrow("Invalid recording size");
  });

  it("rejects bad SSR2 metadata", () => {
    const json = (text: string) => {
      const body = new TextEncoder().encode(text);
      const head = new Uint8Array(8);
      head.set(new TextEncoder().encode("SSR2"));
      new DataView(head.buffer).setUint32(4, body.length, true);
      return buffer(new Uint8Array([...head, ...body, ...new Uint8Array(4)]));
    };
    expect(() => openSession(json("[]"))).toThrow("Invalid metadata");
    expect(() => openSession(json("null"))).toThrow("Invalid metadata");
    expect(() => openSession(buffer(ssr2({}, []).subarray(0, 10)))).toThrow();
  });
});

describe("bundled sample recordings", () => {
  it("opens turn.ssr as 500 paired EKF/UKF frames with truth", () => {
    const { frames, metadata } = openSession(sample("turn.ssr"));
    expect(metadata).toEqual({}); // SSR1
    expect(frames).toHaveLength(500);
    expect(frames.every((f) => f.tracks.length === 25 && f.sigma?.length === 25)).toBe(true);
    expect(frames[0].truth).toHaveLength(25);
    expect(frames.map((f) => f.seq)).toEqual(frames.map((_, i) => i));
  });

  it("opens radar.ssr as 800 frames with scenario metadata", () => {
    const { frames, metadata } = openSession(sample("radar.ssr"));
    expect(frames).toHaveLength(800);
    expect(metadata).toMatchObject({ scenario: "radar", frame_count: 800 });
    expect(frames[799].time).toBeCloseTo(39.95, 2);
    expect(frames[100].tracks.every((t) => Number.isFinite(t.nees))).toBe(true);
    expect(frames[100].sigma![0].type).toBe(2);
  });

  it("opens compare.ssr as 240 SSP1 frames from two independent trackers", () => {
    const { frames, metadata } = openSession(sample("compare.ssr"));
    expect(frames).toHaveLength(240);
    expect(metadata).toMatchObject({
      comparison: "trackers", filters: ["Nominal", "High Q"], frame_count: 240, seed: 42,
    });
    expect(frames.every((f) => f.pair?.length === 2)).toBe(true);
    const ukf = openSession(sample("compare.ssr"), true).frames;
    expect(ukf[120].tracks).toBe(ukf[120].pair![1].tracks);
  });
});

describe("frozen legacy vectors and golden files", () => {
  const manifest = JSON.parse(
    readFileSync(new URL("../tests/fixtures/legacy_vectors.json", import.meta.url), "utf8"),
  );
  const fromHex = (hex: string) =>
    buffer(Uint8Array.from(hex.match(/../g)!.map((b) => parseInt(b, 16))));

  it("decodes every shared hex vector identically to Python", () => {
    const bare = manifest.vectors.bareSs01;
    const fBare = decode(fromHex(bare.hex));
    expect([fBare.seq, fBare.time, fBare.tracks.length]).toEqual([bare.seq, bare.time, 1]);
    expect([fBare.tracks[0].id, fBare.tracks[0].flags, fBare.tracks[0].dof]).toEqual([
      bare.trackId, bare.flags, bare.dof,
    ]);
    expect([...fBare.tracks[0].mean]).toEqual(bare.mean);
    expect(fBare.tracks[0].nis).toBeCloseTo(bare.nis, 6);

    const sm = manifest.vectors.sm01Single;
    const fSm = decode(fromHex(sm.hex));
    expect(fSm.tracks).toHaveLength(sm.trackCount);
    expect(fSm.tracks[0].nees).toBeCloseTo(sm.matchedNees, 9);
    expect(fSm.truth![1]).toBeUndefined();
    expect(fSm.scene).toEqual(sm.scene);

    const ns = manifest.vectors.noScoreSingle;
    const fNs = decode(fromHex(ns.hex));
    expect([fNs.tracks[0].flags, fNs.tracks[0].dof]).toEqual([ns.unscoredFlags, ns.unscoredDof]);
    expect([fNs.tracks[0].nis, fNs.tracks[0].avg, fNs.tracks[0].limit].every(Number.isNaN)).toBe(true);

    const ssp = manifest.vectors.ssp1Pair;
    const fSsp = decode(fromHex(ssp.hex));
    expect([fSsp.pair![0].tracks.length, fSsp.pair![1].tracks.length]).toEqual([ssp.sideACount, ssp.sideBCount]);
    expect(fSsp.pair![0].tracks[0].nees).toBeCloseTo(ssp.sideANees, 9);

    const ssr1 = openSession(fromHex(manifest.vectors.ssr1Recording.hex));
    expect(ssr1.frames).toHaveLength(manifest.vectors.ssr1Recording.frameCount);
    expect(ssr1.metadata).toEqual({});

    const ssr2 = openSession(fromHex(manifest.vectors.ssr2Recording.hex));
    expect(ssr2.frames).toHaveLength(manifest.vectors.ssr2Recording.frameCount);
    expect(ssr2.metadata).toEqual(manifest.vectors.ssr2Recording.metadata);
  });

  it("reproduces the documented 24-byte length-ambiguity hazard", () => {
    const hazard = manifest.vectors.lengthAmbiguityHazard;
    const f = decode(fromHex(hazard.hex));
    expect(f.truth![0]![0]).toBeCloseTo(hazard.firstTruthFloat, -6);
    expect(f.tracks[0].nees / hazard.nees).toBeCloseTo(1, 6);
    expect(f.tracks[0].nees).toBeGreaterThan(1.3e25);
  });

  for (const [name, spec] of Object.entries<Record<string, unknown>>(manifest.goldenFiles)) {
    it(`decodes golden file ${name} to its frozen fields`, () => {
      const raw = readFileSync(new URL(`../${spec.path as string}`, import.meta.url));
      expect(raw.byteLength).toBe(spec.bytes);
      const { frames, metadata } = openSession(buffer(raw));
      expect(frames).toHaveLength(spec.frameCount as number);
      expect(metadata).toEqual(spec.metadata);
      const first = frames[0], last = frames[frames.length - 1];
      expect([first.seq, last.seq]).toEqual([spec.firstSeq, spec.lastSeq]);
      expect(first.time).toBeCloseTo(spec.firstTime as number, 5);
      expect(last.time).toBeCloseTo(spec.lastTime as number, 5);
      expect([first.tracks.length, last.tracks.length]).toEqual([spec.firstTrackCount, spec.lastTrackCount]);
      expect(Boolean(first.sigma)).toBe(spec.paired);
      expect(Boolean(first.pair)).toBe(spec.ssp1);
      if (typeof spec.firstTrackNees === "number")
        expect(first.tracks[0].nees).toBeCloseTo(spec.firstTrackNees, 9);
      if (spec.firstScene) expect(first.scene).toEqual(spec.firstScene);
      if (spec.lastScene) expect(last.scene).toEqual(spec.lastScene);
      if (typeof spec.frame100Ekf0Nees === "number") {
        expect(frames[100].ekf[0].nees).toBeCloseTo(spec.frame100Ekf0Nees, 9);
        expect(frames[100].sigma![0].nees).toBeCloseTo(spec.frame100Ukf0Nees as number, 9);
      }
      if (typeof spec.frame120SideACount === "number") {
        expect(frames[120].pair![0].tracks).toHaveLength(spec.frame120SideACount);
        expect(frames[120].pair![1].tracks).toHaveLength(spec.frame120SideBCount as number);
      }
      if (name === "no_score.ssr") {
        expect([first.tracks[0].nis, first.tracks[0].avg, first.tracks[0].limit].every(Number.isNaN)).toBe(true);
        expect(last.tracks[0].flags).toBe(6);
        expect(last.tracks[0].nis).toBeNaN();
      }
    });
  }
});

describe("named golden frame", () => {
  it("decodes the Python codec's recording with generic and particle rows and an unscored row", () => {
    const raw = readFileSync(new URL("../tests/fixtures/golden.ssr", import.meta.url));
    const { frames, metadata } = openSession(buffer(raw));
    expect(metadata.scenario).toBe("golden");
    expect(frames).toHaveLength(1);
    const [a, b, c] = frames[0].tracks;
    expect([a.type, b.type, c.type]).toEqual([0, 3, 0]);
    expect([a.flags, b.flags, c.flags]).toEqual([0, 1, 4]);
    expect(a.nis).toBe(2.5);
    expect(Number.isNaN(c.nis)).toBe(true);
  });
});

describe("detections block", () => {
  const fixture = (name: string) => new URL(`../tests/fixtures/${name}`, import.meta.url);
  const hex = (text: string) => buffer(Uint8Array.from(Buffer.from(text, "hex")));
  const nan = (v: number | null) => (v === null ? NaN : v);

  it("decodes the shared vectors, including unavailable coordinates and unassigned detections", () => {
    const vectors = JSON.parse(readFileSync(fixture("detections_vectors.json"), "utf8"));
    for (const item of vectors.valid) {
      const d = decode(hex(item.message_hex)).detections!;
      expect(Array.from(d.points).map((v) => (Number.isNaN(v) ? null : v))).toEqual(item.points.flat());
      expect(d.links.map((side) => Array.from(side).map((v) => (v === 0xffffffff ? null : v)))).toEqual(item.links);
      expect(d.truncated).toBe(item.truncated);
    }
  });
  it("rejects each invalid block", () => {
    const vectors = JSON.parse(readFileSync(fixture("detections_vectors.json"), "utf8"));
    for (const item of vectors.invalid) expect(() => decode(hex(item.message_hex)), item.name).toThrow(/dets/);
  });
  it("recovers the Python decoder's points and distinct A/B links from the seeded crossing", () => {
    const expected = JSON.parse(readFileSync(fixture("crossing_dets.json"), "utf8")).scans;
    const { frames } = openSession(buffer(readFileSync(new URL("../examples/crossing.ssr", import.meta.url))));
    expect(frames).toHaveLength(expected.length);
    let different = 0;
    frames.forEach((frame, i) => {
      const d = frame.detections!;
      expect(Array.from(d.points)).toEqual(expected[i].points.flat().map(nan));
      const as = (side: Uint32Array) => Array.from(side).map((v) => (v === 0xffffffff ? null : v));
      expect(as(d.links[0])).toEqual(expected[i].a);
      expect(as(d.links[1])).toEqual(expected[i].b);
      if (as(d.links[0]).join() !== as(d.links[1]).join()) different++;
    });
    expect(different).toBeGreaterThan(20);
  });
});
