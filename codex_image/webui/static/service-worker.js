const CACHE_NAME = "ilab-conjure-shell-05594a62a971b10b20d464596831fe29f7981f589e1fd0003e73209a924aea00";
const APP_SHELL_URLS = [
  "/",
  "/history",
  "/manifest.webmanifest",
  "/static/styles.css?v=5bd5615879e3405377815ee36701482f41870c08c69920a118cae56a26a8cb5d",
  "/static/app.js?v=01d24b558ff58079a55c7d6f74b045cfe464e93de5faf8d5f51e7e5dc2195588",
  "/static/history.js?v=3bc9fc512914b0f9fda7ca2a789b678b97c3e00a166f500130e5a88aafac4962",
  "/static/pwa.js?v=2a527ef9538018ad1791592f81a5919919ff15735ddb858a5dd73629d2f567b5",
  "/static/icons/ui.svg?v=1",
  "/static/image-editor-fill-worker.js?v=1",
  "/static/brand/favicon.svg",
  "/static/brand/pwa-icon-192.png",
  "/static/brand/pwa-icon-512.png"
];
const APP_SHELL_ASSETS = new Set(APP_SHELL_URLS.filter(url => url.startsWith("/static/") || url === "/manifest.webmanifest"));

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME)
      .then((cache) => cache.addAll(APP_SHELL_URLS))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((key) => key.startsWith("ilab-conjure-shell-") && key !== CACHE_NAME).map((key) => caches.delete(key))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const { request } = event;
  if (request.method !== "GET") return;

  const requestUrl = new URL(request.url);
  if (requestUrl.origin !== self.location.origin) return;
  if (request.headers.has("Range") || request.headers.has("If-None-Match") || request.headers.has("If-Modified-Since")) return;

  if (request.mode === "navigate") {
    event.respondWith(
      fetch(request).catch(async () => {
        const cache = await caches.open(CACHE_NAME);
        return cache.match(requestUrl.pathname === "/history" ? "/history" : "/");
      })
    );
    return;
  }

  if (!APP_SHELL_ASSETS.has(requestUrl.pathname + requestUrl.search)) return;

  event.respondWith(
    caches.open(CACHE_NAME).then(async (cache) => await cache.match(request) || fetch(request))
  );
});
