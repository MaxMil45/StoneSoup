import { expect, it } from "vitest";
import { report } from "./report.ts";
import { decode } from "./frame.ts";
import { join, sceneBytes, ss01, ssp1, paired, buffer } from "./testing.ts";
it("includes both filters and trackers, empty scene components and literal labels", () => {
  const rows = [{ id: 1, mean: [1, 1, 1, 1, 1, 1], flags: 1 }];
  const truth = [Array(6).fill(0)];
  const a = ss01(0, 0, rows, truth);
  const b = join(ss01(0, 0, []), sceneBytes([9, 7, 1, 0, 2]));
  const html = report(
    [a, paired(0, 0, rows, truth), ssp1(a, b), b].map((x) => decode(buffer(x))),
    { labels: { 1: "<i>test</i>" } },
  );
  for (const s of [
    "Tracker A",
    "Tracker B",
    "EKF",
    "UKF",
    "Single",
    "6.00",
    "7.00",
    "missing",
    "&lt;i&gt;",
    "<svg",
  ])
    expect(html).toContain(s);
  expect(html).not.toContain("<i>");
  expect(html).toContain("4 scans");
  expect(report([decode(buffer(a))], {})).toContain("1 scan</p>");
});
