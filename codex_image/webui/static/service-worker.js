const CACHE_NAME = "ilab-conjure-shell-e3b7eb4e78b34354503ffd568a5b94db7d8347f1f084a0a155c69364e0580e4a";
const APP_SHELL_URLS = [
  "/",
  "/history",
  "/manifest.webmanifest",
  "/static/styles.css?v=5bd5615879e3405377815ee36701482f41870c08c69920a118cae56a26a8cb5d",
  "/static/app.js?v=48fe12cbe6a865d61f6a59b28a0307908506d631fb4fc126a5a6eba548de9089",
  "/static/history.js?v=7a819b54447c8bab798b56737f06e7d917041a3affa91783fc7a5e566f94a235",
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
