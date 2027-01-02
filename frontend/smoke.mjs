import { createRequire } from "node:module";
import { chromium } from "playwright-core";
import { spawn, spawnSync } from "node:child_process";
import { once } from "node:events";
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { PNG } from "pngjs";
const axePath = createRequire(import.meta.url).resolve("axe-core/axe.min.js");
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
  await page.addInitScript(() => {
    window.violations = [];
    document.addEventListener("securitypolicyviolation", e => window.violations.push(e.violatedDirective));
  });
  const root = site.resolvedUrls.local[0];
  await page.route("https://shared.example/demo.ssr", route => route.fulfill({
    path: "../examples/radar.ssr", headers: { "Access-Control-Allow-Origin": "*" },
  }));
  await page.goto(root + "?recording=https://shared.example/demo.ssr");
  await page.waitForFunction(() => document.querySelector("#count").textContent === "25");
  assert.deepEqual(await page.evaluate(() => window.violations), []);
  assert.ok(await page.locator('meta[http-equiv="Content-Security-Policy"]').count());
  await page.goto(root + "?producer=ws://localhost:8765/compare");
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
    document.querySelector("#state").textContent.includes("ANIS over limit"),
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
  // Keyboard & accessibility pass on the populated alert view.
  assert.match(await page.textContent("#plotSummary"), /above bound — alert/);
  assert.match(await page.textContent("#metrics"), /⚠/);
  // Sortable track table checks (review mode): scoped meanState, sorting, keyboard selection, no aria-live.
  assert.equal(await page.locator("#meanState tbody tr").count(), 3);
  assert.equal(await page.locator("#trackTableBody tr").count(), 25);
  assert.equal(await page.getAttribute("#trackTable", "aria-live"), null);
  assert.equal(await page.getAttribute("#trackTableBody", "aria-live"), null);
  await page.click("#trackTable thead button[data-sort='anis']");
  assert.equal(await page.locator("#trackTable thead th:nth-child(4)").getAttribute("aria-sort"), "descending");
  const topAnisId = await page.locator("#trackTableBody tr").first().getAttribute("data-track-id");
  const topAnisBtn = page.locator(`#trackTableBody tr[data-track-id='${topAnisId}'] .track-select`);
  await topAnisBtn.focus();
  await page.keyboard.press("Enter");
  assert.equal(await page.locator("#pick").inputValue(), topAnisId);
  assert.equal(await topAnisBtn.getAttribute("aria-pressed"), "true");
  await page.click("#trackTable thead button[data-sort='id']");
  await page.selectOption("#pick", "1");
  await page.keyboard.press("?");
  assert.equal(await page.isVisible("#shortcuts"), true);
  await page.keyboard.press("Escape");
  assert.equal(await page.isVisible("#shortcuts"), false);
  await page.keyboard.press("a");
  await page.keyboard.press("+");
  await page.keyboard.press("r");
  await page.click("#palette");
  assert.equal(await page.getAttribute("#palette", "aria-pressed"), "true");
  await page.click("#palette");
  const runAxe = async (label) => {
    if (!(await page.evaluate(() => Boolean(window.axe)))) await page.evaluate(readFileSync(axePath, "utf8"));
    const results = await page.evaluate(() => window.axe.run());
    const bad = results.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
    assert.deepEqual(bad, [], `axe ${label} violations: ` + JSON.stringify(bad.map((v) => ({ id: v.id, impact: v.impact, nodes: v.nodes.map((n) => n.html) }))));
  };
  await runAxe("populated");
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
    document.querySelector("#status").textContent.includes("RECORDING"),
  );
  assert.equal(await page.textContent("#time"), "0.00 s");
  await page.locator("input[type=range]").fill("383");
  await page.waitForFunction(() =>
    document.querySelector("#state").textContent.includes("ANIS over limit"),
  );
  assert.match(await page.textContent("#state"), /UKF/);
  // A click on a diamond goes to its peak, not to the scan under the pointer, which is just before it here.
  const diamond = await page.evaluate(() => {
    const lane = document.querySelector("#lifetime").getBoundingClientRect();
    const all = [...document.querySelectorAll("#lifetime .peak")].map((m) => m.getBoundingClientRect());
    return { x: all[0].left + 2 - lane.left, y: lane.height / 2 };
  });
  await page.locator("#lifetime").click({ position: diamond });
  await page.waitForFunction(() => document.querySelector("#previous").disabled);
  assert.equal(await page.locator("#state.warn").count(), 1, "a diamond should open on an alert");
  // Space opens and closes the numbers when they have the focus, and otherwise plays.
  const opened = await page.evaluate(() => document.querySelector("#numbers").open);
  await page.locator("#numbers summary").focus();
  await page.keyboard.press("Space");
  assert.equal(await page.evaluate(() => document.querySelector("#numbers").open), !opened);
  assert.equal(await page.getAttribute("#pause", "aria-label"), "Play");
  await page.keyboard.press("Space");
  // Viewer keys do nothing behind the shortcuts, and the focus stays in them.
  const held = await page.textContent("#time");
  await page.keyboard.press("?");
  await page.keyboard.press("ArrowRight");
  await page.keyboard.press("Tab");
  assert.equal(await page.textContent("#time"), held);
  assert.equal(await page.evaluate(() => document.querySelector("header, footer, aside").contains(document.activeElement)), false);
  await page.keyboard.press("?");
  assert.equal(await page.isVisible("#shortcuts"), false);
  // Play at the end of a recording starts it again.
  await page.locator("input[type=range]").fill(await page.getAttribute("input[type=range]", "max"));
  await page.click("#pause");
  await page.waitForFunction(() => parseFloat(document.querySelector("#time").textContent) < 5);
  await page.click("#pause");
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
  // Live mode track table focus survival across live NIS sorting updates.
  await page.click("#trackTable thead button[data-sort='nis']");
  assert.equal(await page.locator("#trackTable thead th:nth-child(3)").getAttribute("aria-sort"), "descending");
  const liveFocusId = await page.locator("#trackTableBody tr").nth(3).getAttribute("data-track-id");
  await page.locator(`#trackTableBody tr[data-track-id='${liveFocusId}'] .track-select`).focus();
  const tLive1 = await page.textContent("#time");
  await page.waitForFunction((prev) => document.querySelector("#time").textContent !== prev, tLive1);
  const tLive2 = await page.textContent("#time");
  await page.waitForFunction((prev) => document.querySelector("#time").textContent !== prev, tLive2);
  const stillFocusedId = await page.evaluate(() =>
    document.activeElement?.closest("#trackTableBody tr")?.getAttribute("data-track-id") ?? null,
  );
  assert.equal(stillFocusedId, liveFocusId, "focus did not survive live sorting in track table");
  assert.deepEqual(errors, []);
  await page.selectOption("#samples", "radar.ssr");
  await page.waitForFunction(() => document.querySelector("#scenario").textContent.includes("RADAR"));
  await page.click("#fit");
  // The radar recording's sensor position is marked in the WebGPU view without invented coverage.
  await page.waitForFunction(() => document.querySelector("#tags").textContent.includes("SENSOR"));
  await page.click("#modes button:text-is('NEES')");
  assert.match(await page.textContent("#plotKey"), /NEES/);
  assert.deepEqual(await page.evaluate(() => window.violations), []);
  await page.selectOption("#samples", "compare.ssr");
  await page.waitForFunction(() => document.querySelector("#ekf").textContent === "Nominal");
  await page.locator("input[type=range]").fill("2");
  await page.waitForFunction(() => document.querySelector("#pick").options.length > 0);
  assert.match(await page.innerText("#summary"), /ANEES\s+[0-9.]+/);
  assert.equal(await page.textContent("#ukf"), "High Q");
  await page.click("#ukf");
  await page.waitForFunction(() => document.querySelector("#pick").options.length === 0);
  await page.locator("input[type=range]").fill("100");
  await page.waitForFunction(() => document.querySelector("#state").textContent.includes("High Q"));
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
  const labelled = { name: "coast.ssr", mimeType: "application/octet-stream",
    buffer: Buffer.concat([header, meta, packet]) };
  await page.setInputFiles("#file", labelled);
  await page.waitForFunction(() => document.querySelector("#state").textContent.includes("Coasting"));
  assert.match(await page.textContent("#plain"), /^No measurement: predicting/);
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
  await page.waitForFunction(() => document.querySelector("#state").textContent.includes("No score"));
  assert.match(await page.textContent("#metrics"), /NIS\u2014 \/ [0-9.]+ANIS\u2014 \/ \u2014/);
  // The Stone Soup-free codec's golden recording: a generic and a particle filter are not shown as EKF.
  await page.setInputFiles("#file", "../tests/fixtures/golden.ssr");
  await page.waitForFunction(() => document.querySelector("#count").textContent === "3");
  await page.selectOption("#pick", "1");
  await page.waitForFunction(() => document.querySelector("#state").textContent.includes("GENERIC"));
  await page.selectOption("#pick", "2");
  await page.waitForFunction(() => document.querySelector("#state").textContent.includes("PARTICLE"));
  assert.doesNotMatch(await page.textContent("#state"), /EKF/);
  // A recording with the optional dets block opens, and the viewer reads both trackers' tracks.
  await page.setInputFiles("#file", "../examples/crossing.ssr");
  await page.waitForFunction(() => document.querySelector("#scenario").textContent.includes("WIDE GATE") || document.querySelector("#count").textContent !== "3");
  // The detection overlay on the seeded crossing: tracker A and B use different detections, in either renderer.
  const overlay = async (target, renderer) => {
    await target.setInputFiles("#file", "../examples/crossing.ssr");
    await target.waitForFunction(() => !document.querySelector("#detections").hidden);
    await target.locator("input[type=range]").fill("24");
    await target.waitForFunction(() => document.querySelector("#time").textContent === "12.00 s");
    const shot = async () => PNG.sync.read(await target.locator("canvas").screenshot());
    // The WebGPU scene animates, so count pixels in the overlay's green instead of diffing whole frames.
    const green = ({ data }) => {
      let n = 0;
      for (let i = 0; i < data.length; i += 4)
        if (data[i + 1] > 90 && data[i + 1] - data[i] > 40 && data[i + 1] - data[i + 2] > 25) n++;
      return n;
    };
    if (await target.getAttribute("#detections", "aria-pressed") !== "true") await target.click("#detections");
    assert.match(await target.getAttribute("#detections", "aria-label"), /^Detections: 4 detections, \d+ used by tracker A/);
    // What the renderer submitted, as the toggle reports it (frame 24: A uses three detections, B one).
    const drawn = () => target.evaluate(() => [document.querySelector("#detections").dataset.drawn,
      document.querySelector("#detections").dataset.linked].join("/"));
    await target.waitForFunction(() => document.querySelector("#detections").dataset.drawn === "4");
    assert.equal(await drawn(), "4/3", renderer + ": tracker A links");
    // A WebGPU canvas is not captured on the CI runner, so count green pixels there only on a machine with a GPU.
    const pixels = renderer === "canvas" || !process.env.CI;
    await target.waitForTimeout(300);
    const onA = pixels ? green(await shot()) : 0;
    await target.click("#detections");
    await target.waitForFunction(() => document.querySelector("#detections").dataset.drawn === "0");
    await target.waitForTimeout(300);
    const off = pixels ? green(await shot()) : 0;
    if (pixels) console.log(renderer, "green pixels: A", onA, "off", off);
    assert.ok(!pixels || onA > off + 40, renderer + ": detections not drawn");
    await target.click("#detections");
    await target.click("#ukf");
    await target.waitForFunction(() => document.querySelector("#detections").getAttribute("aria-label").includes("tracker B"));
    await target.waitForFunction(() => document.querySelector("#detections").dataset.linked === "1");
    assert.equal(await drawn(), "4/1", renderer + ": tracker B links");
    await target.waitForTimeout(300);
    const onB = pixels ? green(await shot()) : 0;
    if (pixels) console.log(renderer, "green pixels: B", onB);
    assert.ok(!pixels || Math.abs(onA - onB) > 40, renderer + ": tracker B shows the same links");
    await target.click("#ekf");
    await target.waitForFunction(() => document.querySelector("#detections").getAttribute("aria-label").includes("tracker A"));
  };
  await overlay(page, "webgpu");
  // The TypeScript producer, run in the browser, writes the same golden frame and a recording the viewer opens.
  const ts = (await import("typescript")).default;
  const source = ts.transpileModule(readFileSync("producer/codec.ts", "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  const goldenSpec = JSON.parse(readFileSync("../tests/fixtures/golden_frame.json", "utf8"));
  const written = await page.evaluate(`(() => {
    const exports = {};
    ${source}
    const spec = ${JSON.stringify(goldenSpec)};
    const frame = exports.packFrame(spec.seq, spec.seconds, spec.rows);
    const recording = exports.packRecording([frame], { scenario: "golden", seed: 0 });
    return { frame: Array.from(frame), recording: Array.from(recording) };
  })()`);
  assert.equal(Buffer.from(written.frame).toString("hex"), goldenSpec.frame_hex);
  assert.ok(Buffer.from(written.recording).equals(readFileSync("../tests/fixtures/golden.ssr")));
  await page.setInputFiles("#file", { name: "ts-golden.ssr", mimeType: "application/octet-stream", buffer: Buffer.from(written.recording) });
  await page.waitForFunction(() => document.querySelector("#count").textContent === "3");
  await page.selectOption("#pick", "2");
  await page.waitForFunction(() => document.querySelector("#state").textContent.includes("PARTICLE"));
  // With a lat/lon origin in the metadata the scene gets a graticule and an origin marker.
  const grounded = Buffer.from(JSON.stringify({ scenario: "ADS-B TEST", origin: { lat: 51.47, lon: -0.4543, name: "LHR" } }));
  const groundHeader = Buffer.from(header);
  groundHeader.writeUInt32LE(grounded.length, 4);
  await page.setInputFiles("#file", { name: "ground.ssr", mimeType: "application/octet-stream",
    buffer: Buffer.concat([groundHeader, grounded, packet]) });
  await page.waitForFunction(() => document.querySelector("#tags").textContent.includes("LHR"));
  await page.waitForFunction(() => /\d\u00b0N/.test(document.querySelector("#tags").textContent)
    && /\d\u00b0[EW]/.test(document.querySelector("#tags").textContent));
  if (process.env.GROUND_SHOT) await page.screenshot({ path: process.env.GROUND_SHOT });
  // A story: a card, captions that seek the frame, tracker and track, marks on the lifecycle strip, and
  // invalid stories dropped without an error. Six paired frames, half a second apart.
  const message = sample.subarray(4, 8 + sample.readUInt32LE(4));
  const storyFile = (story, scenario = "story-test") => {
    const frames = [];
    for (let i = 0; i < 6; i++) {
      const copy = Buffer.from(message);
      for (const at of [4, 4 + 16 + 25 * 128]) {
        copy.writeUInt32LE(i, at + 4);
        copy.writeFloatLE(i / 2, at + 12);
      }
      frames.push(copy);
    }
    const meta = Buffer.from(JSON.stringify({ scenario, story }));
    const head = Buffer.alloc(8);
    head.write("SSR2");
    head.writeUInt32LE(meta.length, 4);
    return { name: "story.ssr", mimeType: "application/octet-stream", buffer: Buffer.concat([head, meta, ...frames]) };
  };
  const checkStory = async (target, renderer) => {
    await target.setInputFiles("#file", storyFile({
      title: "Late timestamps", question: "Why does A drift?",
      captions: [{ time: 0, text: "First." }, { time: 1, text: "B at track 3.", tracker: "b", track: 3 },
        { time: 99, text: "Past the end." }, { time: 0.5, text: "Out of order." }, { time: 2, text: "Second.", tracker: "x" }],
    }));
    await target.waitForFunction(() => !document.querySelector("#story").hidden);
    assert.equal(await target.textContent("#storyTitle"), "Late timestamps", renderer);
    assert.equal(await target.textContent("#storyQuestion"), "Why does A drift?", renderer);
    const caption = () => target.textContent("#captionText");
    const cursor = () => target.locator("input[type=range]").inputValue();
    assert.match(await caption(), /^Caption 1 of 3: First\.$/, renderer);
    assert.equal(await target.locator("#lifetime .caption").count(), 3, renderer);
    assert.equal(await target.isDisabled("#captionPrev"), true, renderer);
    await target.keyboard.press("]");
    await target.waitForFunction(() => document.querySelector("#captionText").textContent.startsWith("Caption 2 of 3"));
    assert.equal(await cursor(), "2", renderer);
    assert.equal(await target.getAttribute("#ukf", "aria-pressed"), "true", renderer);
    await target.waitForFunction(() => document.querySelector("#pick").value === "3");
    await target.click("#captionNext");
    await target.waitForFunction(() => document.querySelector("#captionText").textContent.startsWith("Caption 3 of 3"));
    assert.equal(await cursor(), "5", renderer);
    assert.equal(await target.isDisabled("#captionNext"), true, renderer);
    await target.keyboard.press("[");
    await target.waitForFunction(() => document.querySelector("#captionText").textContent.startsWith("Caption 2 of 3"));
    await target.click("#captionPrev");
    await target.waitForFunction(() => document.querySelector("#captionText").textContent.startsWith("Caption 1 of 3"));
    assert.equal(await cursor(), "0", renderer);
    await target.click("#storyClose");
    assert.equal(await target.isVisible("#story"), false, renderer);
    assert.equal(await target.isVisible("#caption"), true, renderer);
    for (const [i, story] of [{ title: "" }, undefined, "text"].entries()) {
      await target.setInputFiles("#file", storyFile(story, "plain-" + i));
      await target.waitForFunction((n) => document.querySelector("#scenario").textContent === "plain-" + n, i);
      await target.waitForSelector("#story", { state: "hidden" });
      await target.waitForSelector("#caption", { state: "hidden" });
    }
  };
  // Ground overlays from SSR2 metadata: lat/lon and ENU lines drawn under the tracks in either renderer, invalid
  // entries skipped, and a scale bar whose round distance changes with zoom.
  const overlayFile = (overlays) => {
    const metadata = Buffer.from(JSON.stringify({ scenario: "overlay-test", origin: { lat: 51.47, lon: -0.4543, name: "LHR" }, overlays }));
    const head = Buffer.alloc(8);
    head.write("SSR2");
    head.writeUInt32LE(metadata.length, 4);
    return { name: "overlays.ssr", mimeType: "application/octet-stream", buffer: Buffer.concat([head, metadata, packet]) };
  };
  const checkOverlays = async (target, renderer) => {
    // Pixels that differ from the same recording without overlays (the page may use a light or dark theme).
    const shot = async () => PNG.sync.read(await target.locator("canvas").screenshot());
    const changed = (a, b) => {
      let n = 0;
      for (let i = 0; i < a.data.length; i += 4)
        if (Math.abs(a.data[i] - b.data[i]) + Math.abs(a.data[i + 1] - b.data[i + 1]) + Math.abs(a.data[i + 2] - b.data[i + 2]) > 60) n++;
      return n;
    };
    const pixels = renderer === "canvas" || !process.env.CI;
    await target.setInputFiles("#file", overlayFile(undefined));
    await target.waitForFunction(() => document.querySelector("#scenario").textContent === "overlay-test");
    await target.waitForTimeout(300);
    const bare = pixels ? await shot() : undefined;
    await target.setInputFiles("#file", overlayFile([
      { kind: "runway", name: "09L", points: [[51.4775, -0.4614], [51.4777, -0.4333]] },
      { kind: "runway", points_enu_m: [[-20000, -20000], [20000, 20000]] },
      // Starts and ends outside both views, so its name must sit where the line enters the picture.
      { kind: "coast", name: "SHORE", points_enu_m: [[-15000, 1500], [0, 2500], [30000, 500]] },
      { kind: "river", name: "NOPE", points_enu_m: [[0, 0], [1, 1]] },
      { kind: "road", name: "BAD", points_enu_m: [[0, 0]] },
    ]));
    await target.waitForFunction(() => document.querySelector("#tags").textContent.includes("SHORE"));
    const tags = await target.textContent("#tags");
    assert.ok(tags.includes("09L") && !tags.includes("NOPE") && !tags.includes("BAD"), renderer + ": overlay names: " + tags);
    await target.waitForTimeout(300);
    const drawn = pixels ? changed(bare, await shot()) : 0;
    if (pixels) console.log(renderer, "pixels changed by overlays", drawn);
    assert.ok(!pixels || drawn > 300, renderer + ": overlays not drawn");
    // The scale bar is a round 1, 2 or 5 times a power of ten that follows the zoom.
    const scale = () => target.textContent("#scaleText");
    const bar = () => target.evaluate(() => document.querySelector("#scaleBar").getBoundingClientRect().width);
    assert.match(await scale(), /^[125]0* k?m$/, renderer);
    const first = [await scale(), await bar()];
    for (let i = 0; i < 6; i++) await target.keyboard.press("+");
    await target.waitForFunction((was) => document.querySelector("#scaleText").textContent !== was, first[0]);
    const second = [await scale(), await bar()];
    assert.match(second[0], /^[125]0* k?m$/, renderer);
    for (const [, px] of [first, second]) assert.ok(px > 40 && px <= 122, renderer + ": scale bar width " + px);
    console.log(renderer, "scale bar", first.join(" "), "->", second.join(" "));
  };
  await checkStory(page, "webgpu");
  await checkOverlays(page, "webgpu");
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
  const painted = (pixel) => Math.abs(pixel[0] - 6) + Math.abs(pixel[1] - 16) + Math.abs(pixel[2] - 25) > 60;
  await page.setInputFiles("#file", overlap);
  await page.waitForFunction(() => document.querySelector("#count").textContent === "2");
  // The CI runner reads a WebGPU canvas back as transparent black, so its picture is only checked on other machines.
  if (!process.env.CI) {
    const pixel = await centre();
    assert.ok(painted(pixel), "overlap pixel is the clear colour: " + pixel);
  }
  // The same pair with truth and an SM01 scene trailer shows the counts and a GOSPA plot.
  const truth = Buffer.alloc(48);
  for (let i = 6; i < 12; i++) truth.writeFloatLE(NaN, i * 4);
  const trailer = Buffer.alloc(24);
  trailer.write("SM01");
  [104.5, 4.5, 1, 1, 2].forEach((v, i) => trailer.writeFloatLE(v, 4 + i * 4));
  const scened = Buffer.concat([pair, truth, trailer]);
  scened.writeUInt32LE(scened.length - 4, 0);
  await page.setInputFiles("#file", { ...overlap, name: "scene.ssr",
    buffer: Buffer.concat([overlap.buffer.subarray(0, 10), scened]) });
  await page.waitForFunction(() => document.querySelector("#scene").textContent.includes("GOSPA 104.5 m"));
  assert.match(await page.textContent("#scene"), /1 MISSED.*1 FALSE.*2 ID SWITCHES/);
  await page.click("#modes button:has-text('GOSPA')");
  await page.waitForFunction(() => document.querySelector("#plotKey").textContent.startsWith("GOSPA 104.5 m now"));
  const selection = await page.inputValue("#pick");
  await page.click("#switches");
  await page.locator("#switches").press("Home");
  assert.equal(await page.inputValue("#pick"), selection);
  // Empty scene (0 tracks) axe check.
  const emptyFrame = Buffer.alloc(20);
  emptyFrame.writeUInt32LE(16, 0);
  emptyFrame.write("SS01", 4);
  const emptyMeta = Buffer.from(JSON.stringify({ scenario: "empty-a11y" }));
  const emptyHead = Buffer.alloc(8);
  emptyHead.write("SSR2");
  emptyHead.writeUInt32LE(emptyMeta.length, 4);
  await page.setInputFiles("#file", { name: "empty.ssr", mimeType: "application/octet-stream",
    buffer: Buffer.concat([emptyHead, emptyMeta, emptyFrame]) });
  await page.waitForFunction(() => document.querySelector("#count").textContent === "0");
  await runAxe("empty");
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
  // The sorted fallback, last for WebGPU: CI's software GPU stalls on a second WebGPU page, so reuse this one.
  await page.goto(site.resolvedUrls.local[0] + "?oit=0&producer=ws://127.0.0.1:65530");
  await page.waitForFunction(() => document.querySelector("#notice").textContent.includes("No tracker is running"),
    null, { timeout: 60000 });
  await page.setInputFiles("#file", overlap);
  await page.waitForFunction(() => document.querySelector("#count").textContent === "2");
  if (!process.env.CI) assert.ok(painted(await centre()), "sorted fallback drew nothing");

  // Canvas 2D fallback checks: forced ?renderer=2d, missing adapter, rejected device, and device loss.
  // Build a rotated-ellipse SSR2 fixture (east/north cross-covariance xy = 60, xx = 100, yy = 64).
  const rotRow = Buffer.alloc(128);
  rotRow.writeUInt32LE(1, 0);
  rotRow[4] = 1; rotRow[5] = 0; rotRow.writeUInt16LE(3, 6);
  const rotUpper = [100, 0, 60, 0, 0, 0, 1, 0, 0, 0, 0, 64, 0, 0, 0, 1, 0, 0, 25, 0, 1];
  rotUpper.forEach((v, idx) => rotRow.writeFloatLE(v, 32 + idx * 4));
  rotRow.writeFloatLE(2.5, 116); rotRow.writeFloatLE(2.5, 120); rotRow.writeFloatLE(7.8147, 124);
  const rotHead = Buffer.alloc(20);
  rotHead.writeUInt32LE(16 + 128 + 24, 0);
  rotHead.write("SS01", 4);
  rotHead.writeUInt32LE(1, 12);
  const rotTruth = Buffer.alloc(24);
  rotTruth.writeFloatLE(10, 0);
  const rotMeta = Buffer.from(JSON.stringify({ scenario: "rotated-2d" }));
  const rotFileHead = Buffer.alloc(8);
  rotFileHead.write("SSR2"); rotFileHead.writeUInt32LE(rotMeta.length, 4);
  const rotatedFixture = { name: "rotated.ssr", mimeType: "application/octet-stream",
    buffer: Buffer.concat([rotFileHead, rotMeta, rotHead, rotRow, rotTruth]) };

  // Record WebGPU NEES & CSV on the rotated-ellipse fixture first.
  await page.setInputFiles("#file", rotatedFixture);
  await page.waitForFunction(() => document.querySelector("#scenario").textContent.includes("rotated-2d")
    && document.querySelector("#nees").textContent.includes("NEES "));
  const webgpuNees = await page.textContent("#nees");
  const webgpuMetrics = await page.textContent("#metrics");
  const dlGpu = page.waitForEvent("download");
  await page.click("#export");
  const csvGpu = readFileSync(await (await dlGpu).path(), "utf8");

  // 1. Forced Canvas 2D (?renderer=2d): agrees on rotated ellipse, ID, scores and CSV.
  await page.goto(site.resolvedUrls.local[0] + "?renderer=2d&producer=ws://127.0.0.1:65530");
  await page.waitForFunction(() => document.querySelector("#rendererBadge").textContent === "2D");
  await page.setInputFiles("#file", rotatedFixture);
  await page.waitForFunction(() => document.querySelector("#scenario").textContent.includes("rotated-2d")
    && document.querySelector("#nees").textContent.includes("NEES "));
  assert.equal(await page.textContent("#nees"), webgpuNees);
  assert.equal(await page.textContent("#metrics"), webgpuMetrics);
  await overlay(page, "canvas");
  await page.setInputFiles("#file", rotatedFixture);
  await page.waitForFunction(() => document.querySelector("#nees").textContent.includes("NEES "));
  const downloadReport = page.waitForEvent("download");
  await page.click("#report");
  const html = readFileSync(await (await downloadReport).path(),"utf8");
  const offline = await browser.newPage({offline:true});
  await offline.setContent(html);
  assert.ok((await offline.locator("body").innerText()).includes(webgpuNees.split(" ")[1]));
  await offline.close();
  const dl2d = page.waitForEvent("download");
  await page.click("#export");
  const csv2d = readFileSync(await (await dl2d).path(), "utf8");
  assert.equal(csv2d, csvGpu);
  await checkStory(page, "canvas");
  await checkOverlays(page, "canvas");
  assert.ok(painted(await centre()), "Canvas 2D drew nothing for rotated ellipse");

  // Exercise the same state dimensions in the inspector and the plot.
  const headerX = Buffer.alloc(12);
  headerX.write("SSX1");
  headerX.writeUInt32LE(1, 4);
  headerX.writeUInt32LE(rotHead.length - 4 + rotRow.length + rotTruth.length, 8);
  const dims = Buffer.alloc(18);
  dims.write("DIMS");
  dims.writeUInt32LE(10, 4);
  dims[8] = dims[9] = 4;
  const extended = Buffer.concat([headerX, rotHead.subarray(4), rotRow, rotTruth, dims]);
  const prefix = Buffer.alloc(8);
  prefix.write("SSR1");
  prefix.writeUInt32LE(extended.length, 4);
  await page.setInputFiles("#file", {...rotatedFixture, buffer: Buffer.concat([prefix, extended])});
  await page.waitForFunction(() => document.querySelector("#nees").textContent.includes("0.48-11.14"));
  await page.click("#modes button:text-is('NEES')");
  await page.waitForFunction(() => document.querySelector("#plot rect"));
  assert.match(await page.textContent("#bounds"), /0.48-11.14/);

  await page.setInputFiles("#file", labelled);
  await page.waitForFunction(() => document.querySelector("#tags").textContent.includes("<b>TEST</b>"));
  assert.equal(await page.locator("#tags b").count(), 0);

  // 2. Missing WebGPU adapter falls back automatically to Canvas 2D.
  const ctxMissing = await browser.newContext({ viewport: { width: 1360, height: 860 } });
  const pMissing = await ctxMissing.newPage();
  await pMissing.addInitScript(() => {
    Object.defineProperty(navigator, "gpu", {
      value: { requestAdapter: async () => null },
      configurable: true,
    });
  });
  await pMissing.goto(site.resolvedUrls.local[0] + "?producer=ws://127.0.0.1:65530");
  await pMissing.waitForFunction(() => document.querySelector("#rendererBadge").textContent === "2D FALLBACK");
  assert.match(await pMissing.textContent("#fallbackInfo"), /WebGPU.*Chrome/);
  await pMissing.setInputFiles("#file", rotatedFixture);
  await pMissing.waitForFunction(() => document.querySelector("#count").textContent === "1");
  assert.ok(painted(await centre(pMissing)), "missing-adapter fallback drew nothing");
  await ctxMissing.close();

  // 3. Rejected WebGPU device falls back automatically to Canvas 2D.
  const ctxRejected = await browser.newContext({ viewport: { width: 1360, height: 860 } });
  const pRejected = await ctxRejected.newPage();
  await pRejected.addInitScript(() => {
    Object.defineProperty(navigator, "gpu", {
      value: {
        requestAdapter: async () => ({
          requestDevice: async () => {
            throw Error("mock device rejected");
          },
        }),
      },
      configurable: true,
    });
  });
  await pRejected.goto(site.resolvedUrls.local[0] + "?producer=ws://127.0.0.1:65530");
  await pRejected.waitForFunction(() => document.querySelector("#rendererBadge").textContent === "2D FALLBACK");
  assert.match(await pRejected.textContent("#fallbackInfo"), /mock device rejected/);
  await pRejected.setInputFiles("#file", rotatedFixture);
  await pRejected.waitForFunction(() => document.querySelector("#count").textContent === "1");
  assert.ok(painted(await centre(pRejected)), "rejected-device fallback drew nothing");
  await ctxRejected.close();

  // 4. WebGPU device loss switches live to Canvas 2D and preserves the selected track ID.
  await page.addInitScript(() => {
    if (typeof GPUAdapter !== "undefined") {
      const orig = GPUAdapter.prototype.requestDevice;
      GPUAdapter.prototype.requestDevice = async function (...args) {
        const dev = await orig.apply(this, args);
        window.__lastGpuDevice = dev;
        return dev;
      };
    }
  });
  await page.goto(site.resolvedUrls.local[0] + "?producer=ws://127.0.0.1:65530");
  await page.waitForFunction(() => document.querySelector("#rendererBadge").textContent === "WEBGPU");
  await page.setInputFiles("#file", overlap);
  await page.waitForFunction(() => document.querySelector("#count").textContent === "2");
  await page.selectOption("#pick", "2");
  assert.equal(await page.locator("#pick").inputValue(), "2");
  await page.evaluate(() => window.__lastGpuDevice.destroy());
  await page.waitForFunction(() => document.querySelector("#rendererBadge").textContent === "2D FALLBACK");
  assert.equal(await page.locator("#pick").inputValue(), "2");
  assert.ok(painted(await centre()), "device-loss fallback drew nothing");
  assert.deepEqual(errors, []);

  // Mobile layout & touch input checks: 390x844 portrait and 844x390 landscape.
  const ctxMobile = await browser.newContext({
    viewport: { width: 390, height: 844 },
    hasTouch: true,
    isMobile: true,
  });
  const pMobile = await ctxMobile.newPage();
  const mobileErrors = [];
  pMobile.on("pageerror", (e) => mobileErrors.push(e.message));
  const runAxeOn = async (targetPage, label) => {
    if (!(await targetPage.evaluate(() => Boolean(window.axe))))
      await targetPage.evaluate(readFileSync(axePath, "utf8"));
    const results = await targetPage.evaluate(() => window.axe.run());
    const bad = results.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
    assert.deepEqual(
      bad,
      [],
      `axe ${label} violations: ` +
        JSON.stringify(bad.map((v) => ({ id: v.id, impact: v.impact, nodes: v.nodes.map((n) => n.html) }))),
    );
  };
  await pMobile.goto(site.resolvedUrls.local[0] + "?renderer=2d&producer=ws://127.0.0.1:65530");
  await pMobile.waitForFunction(() => document.querySelector("#rendererBadge").textContent === "2D");
  // Before anything is open, a phone can still open a file, from the scene and from the sheet.
  assert.equal(await pMobile.isVisible("#startOpen"), true);
  await pMobile.click("#drawerBtn");
  assert.equal(await pMobile.isVisible("#open"), true);
  await pMobile.click("#closeDrawer");
  await pMobile.selectOption("#samples", "radar.ssr");
  await pMobile.waitForFunction(() => document.querySelector("#count").textContent === "25");
  await pMobile.waitForFunction(() => document.querySelector("#tags").textContent.includes("SENSOR"));
  // Drawer starts closed on phone viewport; check axe with drawer closed.
  assert.equal(await pMobile.isVisible("#drawerBtn"), true);
  assert.equal(await pMobile.isVisible("#inspector"), false);
  assert.equal(await pMobile.getAttribute("#drawerBtn", "aria-expanded"), "false");
  await runAxeOn(pMobile, "mobile-portrait-closed");
  // Scrub timeline on phone viewport.
  await pMobile.locator("input[type=range]").fill("120");
  await pMobile.waitForFunction(() => parseFloat(document.querySelector("#time").textContent) > 0);
  // Test synthetic multi-touch pinch zoom, two-finger pan, and single-finger tap to select.
  await pMobile.click("#labels");
  await pMobile.waitForFunction(() => document.querySelectorAll("#tags .track").length > 0);
  const beforeTouch = await pMobile.evaluate(() => document.querySelector("#extent").textContent);
  const tappedTrack = await pMobile.evaluate(() => {
    const c = document.querySelector("canvas");
    const rect = c.getBoundingClientRect();
    const fire = (type, id, x, y) =>
      c.dispatchEvent(new PointerEvent(type, {
        bubbles: true, cancelable: true, pointerId: id, pointerType: "touch", clientX: x, clientY: y,
      }));
    // Pinch zoom out/in + two-finger pan.
    fire("pointerdown", 1, rect.left + 120, rect.top + 200);
    fire("pointerdown", 2, rect.left + 220, rect.top + 200);
    fire("pointermove", 2, rect.left + 300, rect.top + 240);
    fire("pointermove", 1, rect.left + 100, rect.top + 230);
    fire("pointerup", 1, rect.left + 100, rect.top + 230);
    fire("pointercancel", 2, rect.left + 300, rect.top + 240);
    // Tap a non-selected track label's position to select it.
    const current = document.querySelector("#pick").value;
    const tag = [...document.querySelectorAll("#tags .track")].find(
      (el) => !el.classList.contains("selected") && el.textContent && el.textContent.trim() !== current,
    );
    if (!tag) return null;
    const tr = tag.getBoundingClientRect();
    const x = tr.left + 2;
    const y = tr.top + 2;
    fire("pointerdown", 3, x, y);
    fire("pointerup", 3, x, y);
    return tag.textContent.trim();
  });
  await pMobile.waitForTimeout(100);
  assert.ok(tappedTrack, "expected a visible non-selected track label to tap");
  assert.notEqual(await pMobile.evaluate(() => document.querySelector("#extent").textContent), beforeTouch);
  // Open drawer, check focus & axe, select a track, then close with button and verify focus return.
  await pMobile.click("#drawerBtn");
  assert.equal(await pMobile.isVisible("#inspector"), true);
  assert.equal(await pMobile.getAttribute("#drawerBtn", "aria-expanded"), "true");
  assert.equal(await pMobile.evaluate(() => document.activeElement?.id), "closeDrawer");
  // The keyboard cannot go behind the sheet.
  await pMobile.keyboard.press("Shift+Tab");
  assert.equal(await pMobile.evaluate(() => document.querySelector("header").contains(document.activeElement)
    || document.querySelector("footer").contains(document.activeElement)), false);
  await pMobile.selectOption("#pick", "2");
  assert.equal(await pMobile.locator("#pick").inputValue(), "2");
  await runAxeOn(pMobile, "mobile-portrait-open");
  await pMobile.click("#closeDrawer");
  assert.equal(await pMobile.isVisible("#inspector"), false);
  assert.equal(await pMobile.getAttribute("#drawerBtn", "aria-expanded"), "false");
  assert.equal(await pMobile.evaluate(() => document.activeElement?.id), "drawerBtn");
  // Landscape 844x390: drawer still collapses, scrubbing + track selection + Escape close + axe pass.
  await pMobile.setViewportSize({ width: 844, height: 390 });
  assert.equal(await pMobile.isVisible("#drawerBtn"), true);
  assert.equal(await pMobile.isVisible("#inspector"), false);
  await runAxeOn(pMobile, "mobile-landscape-closed");
  await pMobile.locator("input[type=range]").fill("200");
  await pMobile.waitForFunction(() => parseFloat(document.querySelector("#time").textContent) >= 10);
  await pMobile.click("#drawerBtn");
  assert.equal(await pMobile.isVisible("#inspector"), true);
  await pMobile.selectOption("#pick", "3");
  assert.equal(await pMobile.locator("#pick").inputValue(), "3");
  await runAxeOn(pMobile, "mobile-landscape-open");
  await pMobile.keyboard.press("Escape");
  assert.equal(await pMobile.isVisible("#inspector"), false);
  assert.equal(await pMobile.evaluate(() => document.activeElement?.id), "drawerBtn");
  assert.deepEqual(mobileErrors, []);
  await ctxMobile.close();
  // A tracker running on this computer comes before the introduction.
  const local = await browser.newPage({ viewport: { width: 1360, height: 860 } });
  await local.goto(root);
  await local.waitForFunction(() => document.querySelector("#status").textContent.includes("LIVE"), null, { timeout: 30000 });
  assert.equal(await local.isVisible("#tour"), false);
  await local.close();
  server.kill();
  // The introduction: a bare address plays it, each step shows what its words claim, and skipping leaves the viewer.
  for (const [viewport, query] of [
    [{ width: 1360, height: 860 }, ""], [{ width: 390, height: 844 }, ""], [{ width: 1360, height: 860 }, "?tour&renderer=2d"],
  ]) {
    const intro = await browser.newPage({ viewport });
    const introErrors = [];
    intro.on("pageerror", (e) => introErrors.push(e.message));
    const primary = "#tourActions button:first-child";
    await intro.goto(root + query);
    await intro.waitForSelector("#tour", { timeout: 30000 });
    assert.equal(await intro.textContent("#tourTitle"), "Is this tracker telling the truth?");
    await runAxeOn(intro, "introduction");
    // It plays by itself up to the alert.
    await intro.waitForFunction(() => document.querySelector("#tourTitle").textContent === "Sure to 6 m, wrong by 38 m", null, { timeout: 60000 });
    await intro.waitForFunction(() => document.querySelector("#time").textContent === "35.00 s", null, { timeout: 60000 });
    assert.match(await intro.textContent("#state"), /Constant velocity.*ANIS over limit/);
    await intro.waitForFunction(() => /5\.8 m.*38\.1 m/.test(document.querySelector("#tourBars").textContent));
    await intro.click(primary);
    assert.equal(await intro.textContent("#tourTitle"), "Same measurements, honest answer");
    await intro.waitForFunction(() => /Turn-aware.*ANIS within limit/.test(document.querySelector("#state").textContent));
    assert.equal(await intro.textContent("#time"), "35.00 s");
    await intro.focus(primary);
    await intro.keyboard.press("Enter");
    assert.equal(await intro.isVisible("#tourOwn"), true);
    await runAxeOn(intro, "introduction end");
    await intro.keyboard.press("Enter");
    assert.equal(await intro.isVisible("#tour"), false);
    await intro.waitForSelector("#story");
    assert.match(await intro.textContent("#status"), /RECORDING/);
    // It can be played again, and Escape leaves it.
    // With the truth switched off before, the introduction still shows it, and leaves it off afterwards.
    await intro.click("#truth");
    await intro.click("#intro");
    await intro.waitForSelector("#tour");
    await intro.waitForFunction(() => document.querySelector("#tags").textContent.includes("True position"));
    await intro.keyboard.press("Escape");
    assert.equal(await intro.getAttribute("#truth", "aria-pressed"), "false");
    assert.equal(await intro.isVisible("#tour"), false);
    assert.deepEqual(introErrors, []);
    await intro.close();
  }
  // The guided examples: every link opens at the documented frame and tracker in both renderers, and the
  // rendered page's links are reachable with the Tab key.
  const tour = await browser.newPage({ viewport: { width: 1360, height: 860 } });
  const gallery = readFileSync("../docs/gallery.md", "utf8");
  const queries = [...gallery.matchAll(/\]\(\.\.\/\?(recording=[^)]+)\)/g)].map((m) => m[1]);
  assert.ok(queries.length >= 12);
  for (const query of queries) {
    const params = new URLSearchParams(query);
    for (const canvas of [false, true]) {
      await tour.goto(root + "?" + query + (canvas ? "&renderer=2d" : ""));
      await tour.waitForFunction(
        ([frame, b]) => document.querySelector("input[type=range]").value === frame
          && document.querySelector("#ukf").getAttribute("aria-pressed") === b,
        [params.get("frame"), String(params.get("tracker") === "b")],
        { timeout: 30000 },
      );
      assert.equal(await tour.textContent("#rendererBadge"), canvas ? "2D" : "WEBGPU", query);
      assert.equal(await tour.locator("#count").textContent() !== "0", true, query);
    }
  }
  const rendered = spawnSync(python, ["-c",
    "import markdown;print(markdown.markdown(open('../docs/gallery.md',encoding='utf8').read(),extensions=['fenced_code','tables','toc']))"],
    { encoding: "utf8" });
  assert.equal(rendered.status, 0, rendered.stderr);
  await tour.setContent("<!doctype html><title>Guided examples</title><main>" + rendered.stdout + "</main>");
  const reached = new Set();
  const links = await tour.locator("a").evaluateAll((all) => all.map((a) => a.getAttribute("href")));
  for (let i = 0; i < links.length + 2; i++) {
    await tour.keyboard.press("Tab");
    reached.add(await tour.evaluate(() => document.activeElement.getAttribute("href")));
  }
  reached.delete(null);
  assert.deepEqual([...reached].sort(), [...new Set(links)].sort());
  assert.deepEqual(links.filter((href) => href.startsWith("../?")), queries.map((q) => "../?" + q));
  await tour.close();
} catch (error) {
  // Say what the viewer showed, since CI has no screen to look at.
  for (const selector of ["#status", "#state", "#time", "#notice", "#count"])
    console.log(selector, "=", await page?.textContent(selector, { timeout: 1000 }).catch(() => "?"));
  console.log("labels:", await page?.evaluate(() => {
    const c = document.querySelector("canvas"), scale = document.querySelector("#scaleText").textContent;
    return `${c.clientWidth}x${c.clientHeight}, scale ${scale}: ` + [...document.querySelectorAll("#tags span")]
      .map((s) => `${s.textContent} @ ${s.style.left},${s.style.top}`).join(" | ");
  }).catch((e) => "? " + e));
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
