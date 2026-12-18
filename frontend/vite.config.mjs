import { readFileSync, readdirSync } from "node:fs";
import { fileURLToPath } from "node:url";

// Recordings in ../examples double as samples for the viewer: served at
// samples/<name>.ssr in development and emitted into dist/samples on build.
const examples = fileURLToPath(new URL("../examples/", import.meta.url));
const recordings = () => readdirSync(examples).filter((f) => f.endsWith(".ssr")).sort();

function selectedSamples() {
  const all = recordings();
  const spec = process.env.STONESOUP_BUNDLE_SAMPLES;
  if (spec === undefined || spec === "1" || spec === "all") return all;
  if (spec === "" || spec === "0" || spec === "none") return [];
  const wanted = spec.split(",").map((s) => s.trim()).filter(Boolean);
  for (const name of wanted) {
    if (!all.includes(name)) {
      throw new Error(`Unknown sample in STONESOUP_BUNDLE_SAMPLES: ${name} (available: ${all.join(", ")})`);
    }
  }
  return wanted;
}

const bundled = selectedSamples();

// Only production HTML gets a policy. Vite development uses injected styles and HMR.
const policy = "default-src 'none'; base-uri 'none'; form-action 'none'; script-src 'self'; style-src 'self'; style-src-attr 'unsafe-inline'; img-src 'self' data:; connect-src 'self' http: https: ws: wss:; manifest-src 'self'; worker-src 'self'";
const csp = {
  name: "viewer-csp",
  apply: "build",
  transformIndexHtml(html) {
    return html.replace("<head>", '<head>\n    <meta http-equiv="Content-Security-Policy" content="' + policy + '">');
  },
};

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
    for (const name of bundled)
      this.emitFile({ type: "asset", fileName: "samples/" + name, source: readFileSync(examples + name) });
  },
};

// A relative base lets the same build run from / locally and /StoneSoup/ on GitHub Pages.
export default {
  base: "./",
  define: {
    __BUNDLED_SAMPLES__: JSON.stringify(bundled),
  },
  plugins: [samples, csp],
};
