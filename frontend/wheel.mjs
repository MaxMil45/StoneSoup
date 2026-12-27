// Exercise the installed wheel from outside the checkout, with external requests blocked.
import { chromium } from "playwright-core";
import { spawn } from "node:child_process";
import { createInterface } from "node:readline";
import { tmpdir } from "node:os";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

import { createServer, connect } from "node:net";
import { once } from "node:events";

const browser = await chromium.launch({ channel: "chrome" });
const bin = process.argv[2];
const fixture = fileURLToPath(new URL("../examples/radar.ssr", import.meta.url));
async function run(command, args, expected) {
  if (process.platform === "win32" && command !== "python") {
    const module = command.endsWith("demo") ? "demo" : "viewer";
    args = ["-I", "-c", "from stonesoup_webgpu." + module + " import cli; cli()", ...args];
    command = "python";
  }
  const child = spawn(bin + "/" + command, args, { cwd: tmpdir(), stdio: ["ignore","pipe","inherit"] });
  const page = await browser.newPage();
  let tunnel;
  await page.addInitScript(() => {
    window.violations = [];
    document.addEventListener("securitypolicyviolation", e => window.violations.push(e.violatedDirective));
  });
  try {
    const lines = createInterface({input: child.stdout});
    const timer = setTimeout(() => child.kill(), 30000);
    let url;
    for await (const line of lines) {
      console.log(line); // Names the seed of the live demo.
      url = line.match(/http:\/\/127\.0\.0\.1:\d+\//)?.[0];
      if (url) break;
    }
    clearTimeout(timer);
    assert.ok(url, command);
    // A TCP relay changes the browser-facing port just like ssh -L.
    if (expected === "LIVE" && !args.includes("--scenario")) {
      const port = Number(new URL(url).port);
      tunnel = createServer(client => {
        const remote = connect(port, "127.0.0.1");
        client.on("error", () => remote.destroy());
        remote.on("error", () => client.destroy());
        client.pipe(remote).pipe(client);
      });
      tunnel.listen(0, "127.0.0.1");
      await once(tunnel, "listening");
      url = "http://127.0.0.1:" + tunnel.address().port + "/";
    }
    const unexpected = [];
    await page.route("**/*", route => {
      if (route.request().url().startsWith(url)) return route.continue();
      unexpected.push(route.request().url());
      return route.abort();
    });
    const sockets = [];
    page.on("websocket", socket => sockets.push(socket.url()));
    await page.goto(url + "?renderer=2d");
    await page.waitForFunction(s => document.querySelector("#status").textContent.includes(s), expected);
    if (expected === "RECORDING") {
      assert.equal(await page.textContent("#count"), "25");
      assert.deepEqual(sockets, []);
    } else {
      assert.equal(sockets[0].split("?")[0], url.replace("http:", "ws:") + (args.includes("--scenario") ? "compare" : ""));
      await page.waitForFunction(() => performance.getEntriesByType("resource").some(r => r.name.endsWith("/metadata")));
    }
    assert.deepEqual(await page.evaluate(() => window.violations), []);
    assert.ok(await page.locator('meta[http-equiv="Content-Security-Policy"]').count());
    assert.deepEqual(unexpected, []);
    console.log(command, expected, url);
  } finally {
    await page.close();
    tunnel?.close();
    child.kill();
  }
}
try {
  await run("stonesoup-webgpu", ["view", fixture, "--no-browser"], "RECORDING");
  await run("stonesoup-webgpu-demo", ["--scenario", "radar", "--live"], "LIVE");
  await run("python", ["-I", "-c", "from stonesoup_webgpu import monitor; from datetime import datetime; from itertools import count; monitor(((datetime.now(), []) for _ in count()), port=0)"], "LIVE");
} finally {
  await browser.close();
}
