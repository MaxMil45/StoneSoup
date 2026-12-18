// Run after Vite. Only the hosted build installs an offline application shell.
import { readFileSync, writeFileSync, readdirSync } from "node:fs";
import { createHash } from "node:crypto";
import { PNG } from "pngjs";
if (process.env.STONESOUP_PACKAGE === "1") process.exit(0);
const save = (file, data) => writeFileSync("dist/" + file, data);
const icons = [192, 512].map((size) => {
  const png = new PNG({ width: size, height: size });
  for (let y = 0; y < size; y++)
    for (let x = 0; x < size; x++) {
      const dx = (x - size / 2) / size,
        dy = (y - size / 2) / size;
      const a = (dx - dy) * 0.707,
        b = (dx + dy) * 0.707;
      const r = Math.hypot(a, b * 1.75);
      const color =
        r < 0.055
          ? [255, 192, 106]
          : Math.abs(r - 0.34) < 0.018 || Math.abs(r - 0.21) < 0.015
            ? [102, 230, 218]
            : [8, 18, 28];
      png.data.set([...color, 255], 4 * (y * size + x));
    }
  const src = "icon-" + size + ".png";
  save(src, PNG.sync.write(png));
  return { src, sizes: size + "x" + size, type: "image/png" };
});
save(
  "manifest.webmanifest",
  JSON.stringify({
    name: "Stone Soup tracking viewer",
    short_name: "Stone Soup",
    display: "standalone",
    start_url: "./",
    scope: "./",
    background_color: "#08121c",
    theme_color: "#08121c",
    icons,
  }),
);
save(
  "index.html",
  readFileSync("dist/index.html", "utf8").replace(
    "</head>",
    '<link rel="manifest" href="./manifest.webmanifest"><script defer src="./register.js"></script></head>',
  ),
);
save(
  "register.js",
  `if ("serviceWorker" in navigator && !document.querySelector('meta[name="viewer-mode"]')) {
 navigator.serviceWorker.register("./sw.js",{scope:"./"}).catch(console.warn);
}`,
);
const files = [
  "index.html",
  "register.js",
  "manifest.webmanifest",
  ...icons.map((i) => i.src),
  ...readdirSync("dist/assets")
    .filter((f) => /\.(js|css)$/.test(f))
    .map((f) => "assets/" + f),
];
const hash = createHash("sha256");
for (const file of files)
  hash.update(file).update(readFileSync("dist/" + file));
const worker = readFileSync("worker.js", "utf8");
save(
  "sw.js",
  "const files=" +
    JSON.stringify(files) +
    ", version=" +
    JSON.stringify(hash.update(worker).digest("hex")) +
    ";\n" +
    worker,
);
