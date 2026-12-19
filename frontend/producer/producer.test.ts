import { readFileSync } from "node:fs";
import { request } from "node:http";
import { describe, expect, it } from "vitest";
import { openSession } from "../frame.ts";
import { buffer } from "../testing.ts";
import { FILTER_PARTICLE, packFrame, packRecording, type ProducerRow } from "./codec.ts";
import { serveFrames } from "./server.ts";

const fixture = (name: string) => new URL(`../../tests/fixtures/${name}`, import.meta.url);
const golden = JSON.parse(readFileSync(fixture("golden_frame.json"), "utf8")) as {
  seq: number;
  seconds: number;
  rows: ProducerRow[];
  frame_hex: string;
};
const hex = (b: Uint8Array) => Buffer.from(b).toString("hex");

describe("TypeScript producer codec", () => {
  it("writes the named golden frame byte for byte", () => {
    expect(hex(packFrame(golden.seq, golden.seconds, golden.rows))).toBe(golden.frame_hex);
  });
  it("writes the named golden recording byte for byte", () => {
    const frame = packFrame(golden.seq, golden.seconds, golden.rows);
    const written = packRecording([frame], { scenario: "golden", seed: 0 });
    expect(Buffer.from(written).equals(readFileSync(fixture("golden.ssr")))).toBe(true);
  });
  it("accepts a 21-value upper triangle and nested rows", () => {
    const row = golden.rows[0];
    const flat = (row.cov as number[][]).flat();
    const up = (row.cov as number[][]).flatMap((r, i) => r.slice(i));
    expect(hex(packFrame(0, 0, [{ ...row, cov: flat }]))).toBe(hex(packFrame(0, 0, [{ ...row, cov: up }])));
    expect(hex(packFrame(0, 0, [row]))).toBe(hex(packFrame(0, 0, [{ ...row, cov: flat }])));
  });
  it("marks a row without scores as unscored and rejects out-of-range integers", () => {
    const frame = packFrame(0, 0, [{ ...golden.rows[0], nis: undefined }]);
    expect(frame[16 + 5] & 4).toBe(4);
    expect(() => packFrame(0, 0, [{ ...golden.rows[0], id: -1 }])).toThrow(RangeError);
    expect(() => packFrame(0, 0, [{ ...golden.rows[0], filter: 256 }])).toThrow(RangeError);
    expect(() => packFrame(0, 0, [{ ...golden.rows[0], mean: [1, 2] }])).toThrow(RangeError);
  });
  it("produces a frame the viewer decoder reads with its filter codes", () => {
    const rows = golden.rows.map((r, i) => ({ ...r, filter: i === 1 ? FILTER_PARTICLE : 0 }));
    const { frames } = openSession(buffer(packRecording([packFrame(1, 0.5, rows)], {})));
    expect(frames[0].tracks.map((t) => t.type)).toEqual([0, 3, 0]);
  });
});

describe("Node frame server", () => {
  it("refuses a request whose Host is not loopback", async () => {
    const server = await serveFrames({ frames: [], port: 0 });
    try {
      const status = await new Promise<number>((resolve, reject) => {
        const r = request({ host: "127.0.0.1", port: server.port, path: "/metadata", headers: { Host: "evil.example" } },
          (res) => { res.resume(); resolve(res.statusCode ?? 0); });
        r.on("error", reject);
        r.end();
      });
      expect(status).toBe(403);
    } finally {
      await server.close();
    }
  });
  it("replays the golden frame to a client and rejects a foreign Host or Origin", async () => {
    const frame = packFrame(golden.seq, golden.seconds, golden.rows);
    const server = await serveFrames({ frames: [frame, frame], port: 0, hz: 100, metadata: { scenario: "golden" } });
    try {
      const ws = new WebSocket(server.url);
      ws.binaryType = "arraybuffer";
      const received: Uint8Array[] = [];
      await new Promise<void>((resolve, reject) => {
        ws.onmessage = (event) => {
          received.push(new Uint8Array(event.data as ArrayBuffer));
          if (received.length === 2) resolve();
        };
        ws.onerror = () => reject(new Error("socket error"));
      });
      ws.close();
      expect(received.map(hex)).toEqual([golden.frame_hex, golden.frame_hex]);
      const meta = await fetch(`http://127.0.0.1:${server.port}/metadata`);
      expect(await meta.json()).toEqual({ scenario: "golden" });
      const foreign = await fetch(`http://127.0.0.1:${server.port}/metadata`, { headers: { Origin: "https://evil.example" } });
      expect(foreign.status).toBe(403);
    } finally {
      await server.close();
    }
  });
});
