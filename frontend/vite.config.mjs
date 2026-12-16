import { readFileSync, readdirSync } from "node:fs";
import { fileURLToPath } from "node:url";

// Recordings in ../examples double as samples for the viewer: served at
// samples/<name>.ssr in development and emitted into dist/samples on build.
const examples = fileURLToPath(new URL("../examples/", import.meta.url));
const recordings = () => readdirSync(examples).filter((f) => f.endsWith(".ssr"));

const samples = {
  name: "ssr-samples",
  configureServer(server) {
    server.middlewares.use((req, res, next) => {
      const name = /\/samples\/([\w-]+\.ssr)$/.exec(req.url ?? "")?.[1];
      if (!name || !recordings().includes(name)) return next();
      res.setHeader("Content-Type", "application/octet-stream");
      res.end(readFileSync(examples + name));
    });
  },
  generateBundle() {
    for (const name of recordings())
      this.emitFile({ type: "asset", fileName: "samples/" + name, source: readFileSync(examples + name) });
  },
};

// A relative base lets the same build run from / locally and /StoneSoup/ on GitHub Pages.
export default { base: "./", plugins: [samples] };
