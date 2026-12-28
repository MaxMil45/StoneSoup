import { chromium } from "playwright-core";
import { createServer } from "node:http";
import { once } from "node:events";
import { readFileSync, readdirSync } from "node:fs";
import { extname } from "node:path";
import assert from "node:assert/strict";
const files = new Map(
  readdirSync("dist", { recursive: true, withFileTypes: true })
    .filter((e) => e.isFile())
    .map((e) => {
      const path = (e.parentPath + "/" + e.name).replaceAll("\\", "/").slice(5);
      return ["/StoneSoup/" + path, readFileSync("dist/" + path)];
    }),
);
let update = false;
const server = createServer((req, res) => {
  const path = req.url === "/StoneSoup/" ? "/StoneSoup/index.html" : req.url;
  if (!files.has(path)) {
    res.writeHead(404);
    res.end();
    return;
  }
  res.setHeader(
    "Content-Type",
    {
      ".html": "text/html",
      ".js": "text/javascript",
      ".css": "text/css",
      ".webmanifest": "application/manifest+json",
      ".png": "image/png",
    }[extname(path)] ?? "application/octet-stream",
  );
  let data = files.get(path);
  if (update && path.endsWith("/sw.js"))
    data = data.toString().replace(/version="[^"]+"/, 'version="next"');
  if (update && path.endsWith("/index.html"))
    data = data.toString().replace("<title>", "<title>Updated ");
  res.end(data);
});
server.listen(0, "127.0.0.1");
await once(server, "listening");
const url = "http://127.0.0.1:" + server.address().port + "/StoneSoup/";
const browser = await chromium.launch();
try {
  const context = await browser.newContext();
  const old = await context.newPage();
  await old.goto(url);
  assert.equal(
    await old.evaluate(async () => (await navigator.serviceWorker.ready).scope),
    url,
  );
  await old.reload();
  await old.waitForFunction(() => navigator.serviceWorker.controller !== null);
  await old.evaluate(async () => {
    for (const u of [
      "./?recording=private",
      "./metadata",
      "./samples/radar.ssr",
      "./recording.ssr",
    ])
      await fetch(u);
  });
  const cached = await old.evaluate(async () =>
    (await (await caches.open((await caches.keys())[0])).keys()).map(
      (r) => r.url,
    ),
  );
  assert.ok(cached.length >= 6);
  assert.ok(
    cached.every((u) => u.startsWith(url) && !/[?]|metadata|\.ssr/.test(u)),
  );
  update = true;
  await old.evaluate(async () =>
    (await navigator.serviceWorker.ready).update(),
  );
  await old.waitForFunction(
    async () => !!(await navigator.serviceWorker.ready).waiting,
  );
  assert.ok(!(await old.title()).startsWith("Updated"));
  await old.setInputFiles("#file", "../examples/compare.ssr");
  await old.waitForFunction(() =>
    document.querySelector("#status").textContent.includes("RECORDING"),
  );
  await old.close();
  const next = await context.newPage();
  await next.goto(url + "?check=update");
  await next.waitForFunction(
    async () =>
      (await caches.keys()).length === 1 &&
      (await caches.keys())[0].endsWith(":next"),
  );
  await next.close();
  await context.setOffline(true);
  const cold = await context.newPage();
  await cold.goto(url);
  assert.match(await cold.title(), /^Updated/);
  await cold.setInputFiles("#file", "../examples/radar.ssr");
  await cold.waitForFunction(
    () => document.querySelector("#count").textContent === "25",
  );
  console.log("Scoped update, cache isolation and offline file review passed");
} finally {
  await browser.close();
  server.close();
}
