import { readdirSync, readFileSync } from "node:fs";
import { gzipSync } from "node:zlib";
import { extname } from "node:path";
import { openSession } from "./frame.ts";

const baseline = JSON.parse(
  readFileSync(new URL("./budget.json", import.meta.url)),
);
const totals = { js: 0, css: 0, ssr: 0 };
for (const file of readdirSync("dist", { recursive: true })) {
  const ext = extname(file).slice(1);
  if (!Object.hasOwn(totals, ext)) continue;
  const bytes = readFileSync("dist/" + file);
  totals[ext] +=
    ext === "ssr" ? bytes.length : gzipSync(bytes, { level: 9 }).length;
}
for (const [type, bytes] of Object.entries(totals)) {
  const limit = Math.floor(baseline[type] * 1.1);
  console.log(
    type,
    type === "ssr" ? "raw" : "gzip",
    bytes,
    "bytes, limit",
    limit,
  );
  if (!bytes || bytes > limit) {
    console.error(
      "Missing or over-budget " +
        type +
        ". Review the build and budget.json in the PR.",
    );
    process.exitCode = 1;
  }
}

const fixture = "../examples/radar.ssr";
const data = readFileSync(fixture);
const input = data.buffer.slice(
  data.byteOffset,
  data.byteOffset + data.byteLength,
);
const rates = [];
for (let i = 0; i < 11; i++) {
  const start = performance.now();
  const count = openSession(input).frames.length;
  const elapsed = performance.now() - start;
  if (count !== 800) throw Error("Unexpected radar fixture length");
  if (i >= 2) rates.push((count * 1000) / elapsed);
}
rates.sort((a, b) => a - b);
const median = rates[4];
console.log(
  "Node",
  process.version,
  process.platform,
  process.arch,
  fixture,
  "800 frames, median of 9:",
  Math.round(median),
  "frames/s",
);
