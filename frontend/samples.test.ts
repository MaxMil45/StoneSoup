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

describe("manoeuvre.ssr", () => {
  it("is the first sample in the menu and carries a story that the viewer accepts", async () => {
    const { readFileSync } = await import("node:fs");
    const html = readFileSync(new URL("./index.html", import.meta.url), "utf8");
    const values = [...html.matchAll(/<option value="([^"]*\.ssr)"/g)].map((m) => m[1]);
    expect(values[0]).toBe("manoeuvre.ssr");
    const { openSession } = await import("./frame.ts");
    const { parseStory } = await import("./story.ts");
    const bytes = readFileSync(new URL("../examples/manoeuvre.ssr", import.meta.url));
    const { frames, metadata } = openSession(bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.length));
    expect(frames.length).toBe(180);
    const story = parseStory((metadata as Record<string, unknown>).story);
    expect(story?.captions.map((c) => c.tracker)).toEqual(["a", "a", "b", "a"]);
  });
});

describe("latency.ssr", () => {
  it("follows manoeuvre.ssr in the menu and carries a story that the viewer accepts", async () => {
    const { readFileSync } = await import("node:fs");
    const html = readFileSync(new URL("./index.html", import.meta.url), "utf8");
    const values = [...html.matchAll(/<option value="([^"]*\.ssr)"/g)].map((m) => m[1]);
    expect(values.slice(0, 5)).toEqual(["manoeuvre.ssr", "latency.ssr", "dropout.ssr", "approach.ssr", "harbour.ssr"]);
    const { openSession } = await import("./frame.ts");
    const { parseStory } = await import("./story.ts");
    const bytes = readFileSync(new URL("../examples/latency.ssr", import.meta.url));
    const { frames, metadata } = openSession(bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.length));
    expect(frames.length).toBe(240);
    const story = parseStory((metadata as Record<string, unknown>).story);
    expect(story?.captions.map((c) => c.tracker)).toEqual(["a", "a", "a", "b", "a", "a"]);
  });
});

describe("dropout.ssr", () => {
  it("carries a story and three road overlays that the viewer accepts", async () => {
    const { readFileSync } = await import("node:fs");
    const { openSession } = await import("./frame.ts");
    const { parseStory } = await import("./story.ts");
    const { parseOverlays } = await import("./overlays.ts");
    const bytes = readFileSync(new URL("../examples/dropout.ssr", import.meta.url));
    const { frames, metadata } = openSession(bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.length));
    const meta = metadata as Record<string, unknown>;
    expect(frames.length).toBe(112);
    const story = parseStory(meta.story);
    expect(story?.captions.map((c) => c.tracker)).toEqual([undefined, "b", "a", "b", "b", "a"]);
    expect(parseOverlays(meta.overlays, undefined).map((o) => o.kind)).toEqual(["road", "line", "road"]);
  });
});

describe("approach.ssr", () => {
  it("carries attribution, an origin, a story and two runway overlays that the viewer accepts", async () => {
    const { readFileSync } = await import("node:fs");
    const { openSession } = await import("./frame.ts");
    const { parseStory } = await import("./story.ts");
    const { parseOverlays } = await import("./overlays.ts");
    const bytes = readFileSync(new URL("../examples/approach.ssr", import.meta.url));
    const { frames, metadata } = openSession(bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.length));
    const meta = metadata as Record<string, unknown>;
    expect(frames.length).toBe(50);
    expect(meta.attribution).toBe("Data: adsb.lol (ODbL)");
    const origin = meta.origin as { lat: number; lon: number; name: string };
    expect(origin).toEqual({ lat: 51.47, lon: -0.4543, name: "LHR" });
    const story = parseStory(meta.story);
    expect(story?.captions.map((c) => c.tracker)).toEqual([undefined, "a", "a", "b", "a", "a", "b", "b"]);
    expect(parseOverlays(meta.overlays, origin).map((o) => o.kind)).toEqual(["runway", "runway"]);
  });
});

describe("harbour.ssr", () => {
  it("carries attribution, an origin, a story and the shoreline overlays that the viewer accepts", async () => {
    const { readFileSync } = await import("node:fs");
    const { openSession } = await import("./frame.ts");
    const { parseStory } = await import("./story.ts");
    const { parseOverlays } = await import("./overlays.ts");
    const bytes = readFileSync(new URL("../examples/harbour.ssr", import.meta.url));
    const { frames, metadata } = openSession(bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.length));
    const meta = metadata as Record<string, unknown>;
    expect(frames.length).toBe(40);
    expect(String(meta.attribution)).toContain("NOAA");
    const origin = meta.origin as { lat: number; lon: number; name: string };
    expect(origin).toEqual({ lat: 40.66, lon: -74.04, name: "NYC" });
    const story = parseStory(meta.story);
    expect(story?.captions.map((c) => c.tracker)).toEqual([undefined, undefined, "a", "a", "a", "b", "a", "b"]);
    const lines = parseOverlays(meta.overlays, origin);
    expect(lines.length).toBe(25);
    expect(new Set(lines.map((o) => o.kind))).toEqual(new Set(["coast"]));
  });
});
