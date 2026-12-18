import { chromium } from "playwright-core";
import { spawn } from "node:child_process";
import { once } from "node:events";
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
const python =
  ["../backend/.venv/Scripts/python.exe", "../backend/.venv/bin/python"].find(
    existsSync,
  ) ?? "python";
const server = spawn(python, ["../backend/stream.py"], {
  stdio: ["ignore", "pipe", "inherit"],
});
const ready = Promise.race([
  once(server.stdout, "data"),
  once(server, "exit").then(() => {
    throw Error("Producer exited");
  }),
]);
import { preview } from "vite";
let browser, site, page;
try {
  await ready;
  browser = await chromium.launch({
    channel: "chrome",
    args: [
      "--enable-unsafe-webgpu",
      "--use-angle=swiftshader",
      "--enable-unsafe-swiftshader",
      // A CI runner has no GPU. Without SwiftShader's Vulkan backend Chrome
      // destroys the WebGPU device before the viewer draws its first frame.
      ...(process.env.CI
        ? ["--enable-features=Vulkan", "--use-vulkan=swiftshader",
           "--use-webgpu-adapter=swiftshader", "--disable-vulkan-surface"]
        : []),
    ],
  });
  page = await browser.newPage({
    viewport: { width: 1360, height: 860 },
  });
  page.on("console", (m) => console.log(m.text()));
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  site = await preview({ preview: { host: "127.0.0.1", port: 4173 } });
  await page.goto(site.resolvedUrls.local[0]);
  // The first run computes the 800-frame loop on demand, which is slow on a cold CI cache.
  await page.waitForFunction(
    () => document.querySelector("#count").textContent === "25",
    null,
    { timeout: 60000 },
  );
  const canvas = page.locator("canvas");
  await canvas.evaluate((c) => (c.style.display = "none"));
  await page.waitForTimeout(500);
  await canvas.evaluate((c) => (c.style.display = ""));
  const restored = await page.textContent("#time");
  await page.waitForFunction(
    (t) => document.querySelector("#time").textContent !== t,
    restored,
  );
  assert.equal(await page.isVisible("#notice"), false);
  await page.click("#pause");
  await page.waitForFunction(() => document.querySelector("#status").textContent === "PAUSED");
  const t = await page.textContent("#time");
  await page.waitForTimeout(200);
  assert.equal(await page.textContent("#time"), t);
  await page.waitForFunction(
    () => Number(document.querySelector("input[type=range]").max) >= 390,
  );
  await page.locator("input[type=range]").fill("383");
  await page.waitForFunction(() =>
    document.querySelector("#state").textContent.includes("HIGH ANIS"),
  );
  assert.equal(await page.textContent("#time"), "19.15 s");
  await page.click("#previous");
  await page.waitForFunction(
    () => parseFloat(document.querySelector("#time").textContent) < 19.15,
  );
  await page.click("#next");
  await page.waitForFunction(
    () => document.querySelector("#time").textContent === "19.15 s",
  );
  assert.match(await page.textContent("#anees"), /EKF [0-9.]+ \/ UKF [0-9.]+/);
  assert.match(await page.textContent("#nees"), /NEES [0-9.]+/);
  await page.click("#follow");
  await page.waitForTimeout(200);
  await page.screenshot({ path: "smoke.png" });
  assert.match(await page.textContent("#tags"), /TRUTH/);
  await page.click("#ukf");
  await page.waitForFunction(() =>
    document.querySelector("#state").textContent.includes("UKF"),
  );
  const recording = page.waitForEvent("download");
  await page.click("#save");
  const saved = await recording;
  await page.setInputFiles("#file", await saved.path());
  await page.waitForFunction(() =>
    document.querySelector("#status").textContent.includes("FILE"),
  );
  assert.equal(await page.textContent("#time"), "0.00 s");
  await page.locator("input[type=range]").fill("383");
  await page.waitForFunction(() =>
    document.querySelector("#state").textContent.includes("HIGH ANIS"),
  );
  assert.match(await page.textContent("#state"), /UKF/);
  await page.click("#ekf");
  const downloaded = page.waitForEvent("download");
  await page.click("#export");
  const file = await downloaded;
  assert.equal(file.suggestedFilename(), "T-01.csv");
  assert.equal(await file.failure(), null);
  await page.click("#reset");
  await page.selectOption("#pick", "2");
  await page.click("#live");
  await page.waitForFunction(() =>
    document.querySelector("#tags").textContent.includes("T-02"),
  );
  await page.waitForFunction(() =>
    document.querySelector("#status").textContent.includes("LIVE"),
  );
  assert.deepEqual(errors, []);
  await page.selectOption("#samples", "radar.ssr");
  await page.waitForFunction(() => document.querySelector("#scenario").textContent.includes("RADAR"));
  await page.click("#fit");
  await page.click("#modes button:text-is('NEES')");
  assert.match(await page.textContent("#plotKey"), /NEES/);
  await page.selectOption("#samples", "compare.ssr");
  await page.waitForFunction(() => document.querySelector("#ekf").textContent === "Nominal");
  await page.locator("input[type=range]").fill("2");
  await page.waitForFunction(() => document.querySelector("#pick").options.length > 0);
  assert.match(await page.innerText("#summary"), /ANEES [0-9.]+/);
  assert.equal(await page.textContent("#ukf"), "High Q");
  await page.click("#ukf");
  await page.waitForFunction(() => document.querySelector("#pick").options.length === 0);
  await page.locator("input[type=range]").fill("100");
  await page.waitForFunction(() => document.querySelector("#state").textContent.includes("TRACKER B"));
  await page.click("#ekf");
  // Wrap one synthetic demo packet in SSR2 with stale scores and an untrusted label.
  const sample = readFileSync("../examples/turn.ssr");
  const packet = sample.subarray(4, 8 + sample.readUInt32LE(4));
  const labels = {};
  for (let i = 0; i < packet.readUInt32LE(12); i++) {
    const offset = 20 + i * 128;
    labels[packet.readUInt32LE(offset)] = "<b>TEST</b>";
    packet[offset + 5] = 2;
    packet.writeFloatLE((i % 5 - 2) * 12500, offset + 8);
    packet.writeFloatLE((Math.floor(i / 5) - 2) * 12500, offset + 16);
  }
  const meta = Buffer.from(JSON.stringify({ labels, attribution: "Test data" }));
  const header = Buffer.alloc(8);
  header.write("SSR2");
  header.writeUInt32LE(meta.length, 4);
  await page.setInputFiles("#file", { name: "coast.ssr", mimeType: "application/octet-stream",
    buffer: Buffer.concat([header, meta, packet]) });
  await page.waitForFunction(() => document.querySelector("#state").textContent.includes("COASTING"));
  assert.equal(await page.locator("#pick option").first().textContent(), "<b>TEST</b>");
  assert.equal(await page.getAttribute("#labels", "aria-pressed"), "true");
  assert.ok(await page.locator("#tags .track").count() > 0);
  await page.click("#labels");
  await page.waitForFunction(() => !document.querySelector("#tags .track"));
  assert.equal(await page.locator("#tags b").count(), 0);
  assert.equal(await page.textContent("#credit"), "Test data");
  // The same packet with no scores (flags bit 2, NaN NIS, ANIS and bound) shows dashes, not NaN.
  for (let i = 0; i < packet.readUInt32LE(12); i++) {
    const offset = 20 + i * 128;
    packet[offset + 5] = 4;
    for (const field of [116, 120, 124]) packet.writeFloatLE(NaN, offset + field);
  }
  await page.setInputFiles("#file", { name: "noscore.ssr", mimeType: "application/octet-stream",
    buffer: Buffer.concat([header, meta, packet]) });
  await page.waitForFunction(() => document.querySelector("#state").textContent.includes("NO SCORE"));
  assert.match(await page.textContent("#metrics"), /NIS\u2014 \/ [0-9.]+ANIS\u2014 \/ \u2014/);
  // Two tracks at one spot overlap, so the centre pixel must differ from the empty scene
  // after the order-independent composite pass (and the sorted fallback with ?oit=0).
  const fresh = readFileSync("../examples/turn.ssr");
  const pair = Buffer.from(fresh.subarray(4, 24 + 2 * 128));
  pair.writeUInt32LE(pair.length - 4, 0);
  pair.writeUInt32LE(2, 12);
  for (let i = 0; i < 2; i++) {
    const offset = 20 + i * 128;
    pair[offset + 5] = 0;
    for (const field of [8, 12, 16, 20]) pair.writeFloatLE(0, offset + field);
    pair.writeFloatLE(i * 100, offset + 24);
  }
  const overlap = { name: "overlap.ssr", mimeType: "application/octet-stream",
    buffer: Buffer.concat([header, Buffer.from(JSON.stringify({})), pair]) };
  overlap.buffer.writeUInt32LE(2, 4);
  const centre = (view = page) => view.evaluate(() => new Promise((done) => requestAnimationFrame(() => {
    const canvas = document.querySelector("canvas");
    const copy = document.createElement("canvas");
    copy.width = canvas.width;
    copy.height = canvas.height;
    const context = copy.getContext("2d");
    context.drawImage(canvas, 0, 0);
    done([...context.getImageData(canvas.width >> 1, canvas.height >> 1, 1, 1).data]);
  })));
  const painted = (pixel) => Math.abs(pixel[0] - 6) + Math.abs(pixel[1] - 16) + Math.abs(pixel[2] - 25) > 12;
  await page.setInputFiles("#file", overlap);
  await page.waitForFunction(() => document.querySelector("#count").textContent === "2");
  const pixel = await centre();
  assert.ok(painted(pixel), "overlap pixel is the clear colour: " + pixel);
  const sorted = await browser.newPage({ viewport: { width: 1360, height: 860 } });
  const sortedErrors = [];
  sorted.on("pageerror", (e) => sortedErrors.push(e.message));
  // Load the file straight away: a second live connection is slow on CI's software GPU.
  await sorted.goto(site.resolvedUrls.local[0] + "?oit=0&producer=ws://127.0.0.1:9");
  await sorted.setInputFiles("#file", overlap);
  await sorted.waitForFunction(() => document.querySelector("#count").textContent === "2", null, { timeout: 60000 })
    .catch(async (error) => {
      console.log("sorted page notice =", await sorted.textContent("#notice"));
      throw error;
    });
  assert.ok(painted(await centre(sorted)), "sorted fallback drew nothing");
  assert.deepEqual(sortedErrors, []);
  await sorted.close();
  await page.click("#live");
  await page.waitForFunction(() => document.querySelector("#status").textContent.includes("LIVE"));
  await page.evaluate(() => {
    const original = GPUCanvasContext.prototype.getCurrentTexture;
    GPUCanvasContext.prototype.getCurrentTexture = () => {
      GPUCanvasContext.prototype.getCurrentTexture = original;
      throw Error("test draw fault");
    };
  });
  await page.waitForFunction(() =>
    document.querySelector("#notice").textContent.includes("test draw fault"),
  );
  await page.waitForFunction(
    (t) => document.querySelector("#time").textContent !== t,
    await page.textContent("#time"),
  );
  assert.deepEqual(errors, []);
  assert.ok(await page.isVisible("#notice"));
} catch (error) {
  // Say what the viewer showed, since CI has no screen to look at.
  for (const selector of ["#status", "#state", "#time", "#notice", "#count"])
    console.log(selector, "=", await page?.textContent(selector, { timeout: 1000 }).catch(() => "?"));
  console.log("adapter:", await page?.evaluate(async () => {
    const adapter = await navigator.gpu?.requestAdapter();
    return adapter ? JSON.stringify(adapter.info) : "none";
  }).catch((e) => "? " + e));
  throw error;
} finally {
  server.kill();
  site?.httpServer.close();
  await browser?.close();
}
