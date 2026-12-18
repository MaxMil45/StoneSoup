import { review, type Frame } from "./history.ts";

export function lanes(frames: Frame[], id: number) {
  const { samples, peaks } = review(frames, id);
  const switches: number[] = [];
  const starts: number[] = [];
  const spans: { start: number; end: number; coast: boolean }[] = [];
  samples.forEach((row, i) => {
    if (frames[i].scene?.switches) switches.push(i);
    if (!row) return;
    const coast = !!(row.flags & 2);
    const prev = spans.at(-1);
    if (
      prev &&
      prev.end === i &&
      prev.coast === coast &&
      frames[i].seq === frames[i - 1].seq + 1
    )
      prev.end++;
    else {
      spans.push({ start: i, end: i + 1, coast });
      starts.push(i);
    }
  });
  return {
    switches,
    spans,
    stops: [...new Set([...starts, ...peaks])].sort((a, b) => a - b),
    peaks,
  };
}

export function destination(indices: number[], cursor: number, key: string) {
  if (key === "Home") return indices[0];
  if (key === "End") return indices.at(-1);
  if (key === "ArrowLeft")
    return [...indices].reverse().find((i) => i < cursor) ?? indices[0];
  return indices.find((i) => i > cursor) ?? indices[0];
}
