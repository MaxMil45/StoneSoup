import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { captionFrames, currentCaption, frameAt, parseStory, stepCaption } from "./story.ts";

const cases: { name: string; input: unknown; expected: unknown }[] = JSON.parse(
  readFileSync(new URL("../tests/fixtures/story_cases.json", import.meta.url), "utf8"),
);

describe("parseStory", () => {
  // tests/test_story.py runs the same cases through normalize_story, so the two validators agree.
  for (const c of cases)
    it(c.name, () => {
      const expected = c.expected as { title: string; question?: string; captions: unknown[] } | null;
      expect(parseStory(c.input)).toEqual(expected ? { question: "", ...expected } : undefined);
    });

  it("never throws on odd values", () => {
    for (const odd of [undefined, null, 1, "x", [], { title: 5 }, { title: "T", captions: [null, [], { time: NaN, text: "x" }] }])
      expect(() => parseStory(odd)).not.toThrow();
  });
});

describe("caption stepping", () => {
  const frames = Array.from({ length: 10 }, (_, i) => ({ time: i * 0.5 }));
  const at = captionFrames([{ time: 0, text: "a" }, { time: 1.2, text: "b" }, { time: 3, text: "c" }, { time: 99, text: "d" }], frames);
  it("pins each caption to the first frame at or after its time", () => {
    expect(at).toEqual([0, 3, 6, 9]);
    expect(frameAt(frames, 1)).toBe(2);
    expect(frameAt([], 1)).toBe(0);
  });
  it("finds the current caption and the neighbours", () => {
    expect(currentCaption(at, 0)).toBe(0);
    expect(currentCaption(at, 5)).toBe(1);
    expect(currentCaption([2, 4], 1)).toBe(-1);
    expect(stepCaption(at, 3, -1)).toBe(0);
    expect(stepCaption(at, 3, 1)).toBe(2);
    expect(stepCaption(at, 0, -1)).toBeUndefined();
    expect(stepCaption(at, 9, 1)).toBeUndefined();
    expect(stepCaption(at, 4, -1)).toBe(1);
  });
  it("visits captions that share a frame one by one and prefers the one that fits", () => {
    const tied = [2, 5, 5, 8];
    expect(currentCaption(tied, 5)).toBe(2);
    expect(currentCaption(tied, 6, (i) => i === 1)).toBe(1);
    expect(currentCaption(tied, 5, (i) => i !== 1)).toBe(2);
    expect(stepCaption(tied, 5, 1, 1)).toBe(2);
    expect(stepCaption(tied, 5, -1, 2)).toBe(1);
    expect(stepCaption(tied, 6, -1, 2)).toBe(2);
    expect(stepCaption(tied, 5, 1, 2)).toBe(3);
  });
});
