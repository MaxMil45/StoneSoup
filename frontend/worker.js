/* global self, caches, files, version, URL, Request, fetch */
// Keep the old shell active until all its tabs close. Installation is atomic.
const root = self.registration.scope;
const prefix = "stonesoup:" + root + ":";
const current = prefix + version;
const allowed = new Set(files.map((file) => new URL(file, root).href));
self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(current)
      .then((cache) =>
        cache.addAll(
          [...allowed].map((url) => new Request(url, { cache: "reload" })),
        ),
      ),
  );
});
self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter((key) => key.startsWith(prefix) && key !== current)
            .map((key) => caches.delete(key)),
        ),
      ),
  );
});
self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;
  const url = request.url === root ? root + "index.html" : request.url;
  // Exact URLs only. No runtime writes, query strings, recordings or producer data.
  if (allowed.has(url))
    event.respondWith(
      caches
        .open(current)
        .then(async (cache) => (await cache.match(url)) ?? fetch(request)),
    );
});
