import { describe, expect, it } from "vitest";
import { PointerTracker } from "./pointer.ts";

describe("PointerTracker", () => {
  it("supports one-finger drag and single-finger tap", () => {
    const pt = new PointerTracker();
    pt.down(1, 100, 100);
    expect(pt.move(1, 102, 103)).toEqual({ kind: "drag", dx: 2, dy: 3 });
    expect(pt.up(1)).toEqual({ tap: true });

    pt.down(2, 50, 50);
    expect(pt.move(2, 80, 50)).toEqual({ kind: "drag", dx: 30, dy: 0 });
    expect(pt.up(2)).toEqual({ tap: false });
  });

  it("computes two-finger pan and pinch zoom without triggering a tap", () => {
    const pt = new PointerTracker();
    pt.down(1, 100, 100);
    pt.down(2, 200, 100); // midpoint (150, 100), distance 100

    // Spread fingers apart to distance 200 (zoom in -> scale < 1) and shift midpoint right by 10.
    pt.move(1, 60, 100);
    const second = pt.move(2, 260, 100);
    expect(second.kind).toBe("pinch-pan");
    if (second.kind === "pinch-pan") {
      expect(second.scale).toBeLessThan(1);
    }
    expect(pt.up(1)).toEqual({ tap: false });
    expect(pt.up(2)).toEqual({ tap: false });
  });

  it("handles pointer cancellation cleanly without stuck state", () => {
    const pt = new PointerTracker();
    pt.down(1, 10, 10);
    pt.down(2, 50, 10);
    pt.cancel(1);
    expect(pt.count).toBe(1);
    // Remaining pointer still drags smoothly and does not misfire a tap.
    expect(pt.move(2, 60, 20)).toEqual({ kind: "drag", dx: 10, dy: 10 });
    expect(pt.up(2)).toEqual({ tap: false });
    expect(pt.count).toBe(0);
  });
});
