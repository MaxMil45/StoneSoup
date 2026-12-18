export type PointerGesture =
  | { kind: "none" }
  | { kind: "drag"; dx: number; dy: number }
  | { kind: "pinch-pan"; dx: number; dy: number; scale: number };

/**
 * Multi-touch pointer state machine supporting one-finger orbit, two-finger pan,
 * pinch zoom, tap detection, and clean pointer cancellation.
 */
export class PointerTracker {
  private readonly active = new Map<number, { x: number; y: number }>();
  private moved = 0;
  private wasMulti = false;
  private prevMid: [number, number] | undefined;
  private prevDist = 0;

  get count() {
    return this.active.size;
  }

  private pairMetrics(): { mid: [number, number]; dist: number } | undefined {
    if (this.active.size < 2) return undefined;
    const [[, a], [, b]] = [...this.active.entries()];
    return {
      mid: [(a.x + b.x) / 2, (a.y + b.y) / 2],
      dist: Math.hypot(b.x - a.x, b.y - a.y),
    };
  }

  down(id: number, x: number, y: number) {
    this.active.set(id, { x, y });
    if (this.active.size === 1) {
      this.moved = 0;
      this.wasMulti = false;
      this.prevMid = undefined;
      this.prevDist = 0;
    } else {
      this.wasMulti = true;
      const m = this.pairMetrics();
      this.prevMid = m?.mid;
      this.prevDist = m?.dist ?? 0;
    }
  }

  move(id: number, x: number, y: number): PointerGesture {
    const prev = this.active.get(id);
    if (!prev) return { kind: "none" };
    const dx = x - prev.x;
    const dy = y - prev.y;
    prev.x = x;
    prev.y = y;

    if (this.active.size === 1) {
      this.moved += Math.hypot(dx, dy);
      return { kind: "drag", dx, dy };
    }
    const m = this.pairMetrics();
    if (!m || !this.prevMid) {
      this.prevMid = m?.mid;
      this.prevDist = m?.dist ?? 0;
      return { kind: "none" };
    }
    const panX = m.mid[0] - this.prevMid[0];
    const panY = m.mid[1] - this.prevMid[1];
    const scale = this.prevDist > 1 && m.dist > 1 ? this.prevDist / m.dist : 1;
    this.prevMid = m.mid;
    this.prevDist = m.dist;
    this.moved += Math.hypot(panX, panY) + Math.abs(m.dist - this.prevDist);
    return { kind: "pinch-pan", dx: panX, dy: panY, scale };
  }

  up(id: number): { tap: boolean } {
    const existed = this.active.delete(id);
    if (!existed) return { tap: false };
    const tap = !this.wasMulti && this.moved <= 8 && this.active.size === 0;
    this.resetPairIfNeeded();
    return { tap };
  }

  cancel(id: number) {
    this.active.delete(id);
    this.wasMulti = true;
    this.resetPairIfNeeded();
  }

  reset() {
    this.active.clear();
    this.moved = 0;
    this.wasMulti = false;
    this.prevMid = undefined;
    this.prevDist = 0;
  }

  private resetPairIfNeeded() {
    if (this.active.size < 2) {
      this.prevMid = undefined;
      this.prevDist = 0;
    } else {
      const m = this.pairMetrics();
      this.prevMid = m?.mid;
      this.prevDist = m?.dist ?? 0;
    }
  }
}
