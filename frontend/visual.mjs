import { chromium } from "playwright-core";
import { preview } from "vite";
import { PNG } from "pngjs";
import pixelmatch from "pixelmatch";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import assert from "node:assert/strict";

const browser = await chromium.launch();
const site = await preview({ preview: { host: "127.0.0.1", port: 0 } });
const baseline = "visual.png";
const out = "visual-results";
mkdirSync(out, { recursive: true });
try {
  const page = await browser.newPage({
    viewport: { width: 1360, height: 860 },
    deviceScaleFactor: 1,
    colorScheme: "dark",
    reducedMotion: "reduce",
  });
  await page.goto(
    site.resolvedUrls.local[0] + "?renderer=2d&recording=samples/radar.ssr",
  );
  await page.waitForFunction(
    () => document.querySelector("#count").textContent === "25",
  );
  await page.locator("input[type=range]").fill("383");
  await page.waitForFunction(
    () => document.querySelector("#time").textContent === "19.15 s",
  );
  // Isolate the drawing surface from platform fonts and the changing P95 readout.
  await page.evaluate(() => {
    document.querySelector("#perf").hidden = true;
    const canvas = document.querySelector("canvas");
    canvas.style.width = "960px";
    canvas.style.height = "640px";
  });
  // An unchanged scene is not redrawn, so change the size and back to make every capture a fresh drawing.
  const capture = async () =>
    Buffer.from(
      await page.evaluate(async () => {
        const canvas = document.querySelector("canvas");
        for (const width of ["961px", "960px"]) {
          canvas.style.width = width;
          await new Promise((resolve) =>
            requestAnimationFrame(() => requestAnimationFrame(resolve)),
          );
        }
        return canvas.toDataURL().split(",")[1];
      }),
      "base64",
    );
  if (process.argv.includes("--update"))
    writeFileSync(baseline, await capture());
  const expected = PNG.sync.read(readFileSync(baseline));
  writeFileSync(out + "/expected.png", readFileSync(baseline));
  const compare = (bytes, name) => {
    const actual = PNG.sync.read(bytes);
    writeFileSync(out + "/" + name + ".png", bytes);
    const { width, height } = expected;
    assert.equal(actual.width, width);
    assert.equal(actual.height, height);
    const diff = new PNG({ width, height });
    const count = pixelmatch(
      expected.data,
      actual.data,
      diff.data,
      width,
      height,
      { threshold: 0.08, includeAA: true },
    );
    writeFileSync(out + "/" + name + "-diff.png", PNG.sync.write(diff));
    return count;
  };
  const tolerance = 40;
  for (let i = 0; i < 10; i++) {
    const changed = compare(await capture(), "actual");
    assert.ok(changed <= tolerance, "Changed pixels: " + changed);
  }
  // Negative control. Suppress the inner contour stroke, leaving the fill and outer stroke.
  await page.evaluate(() => {
    const ctx = document.querySelector("canvas").getContext("2d");
    const stroke = ctx.stroke.bind(ctx);
    ctx.stroke = () => {
      if (ctx.lineWidth === 1 && [0.4, 0.7].includes(ctx.globalAlpha)) return;
      stroke();
    };
  });
  const removed = compare(await capture(), "missing-contour");
  console.log("10 captures passed, missing contour changed", removed, "pixels");
  assert.ok(removed > tolerance);
} finally {
  await browser.close();
  site.httpServer.close();
}
