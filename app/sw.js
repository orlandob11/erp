/* Service worker: abre la app sin conexion mostrando la ultima version vista.
   - La API (/api/*) NUNCA se cachea: siempre red (sin red, la cola del
     cliente guarda los gastos nuevos y los sincroniza al volver).
   - Los assets se sirven red primero y se guardan; si no hay red, del cache.
   Sube CACHE_NAME cuando cambies los assets para invalidar a los clientes. */
const CACHE_NAME = "erp-v12";
const SHELL = [
  "/",
  "/app/style.css",
  "/app/script.js",
  "/app/sw.js",
  "/app/icon.svg",
  "/app/apple-touch-icon.png",
  "/app/icon-192.png",
  "/app/manifest.webmanifest",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME)
      .then((cache) => cache.addAll(SHELL))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (event.request.method !== "GET" || url.pathname.indexOf("/api/") === 0) return;
  event.respondWith((async () => {
    try {
      const res = await fetch(event.request);
      const copy = res.clone();
      caches.open(CACHE_NAME).then((cache) => cache.put(event.request, copy));
      return res;
    } catch (err) {
      const hit = await caches.match(event.request, { ignoreSearch: true });
      if (hit) return hit;
      if (event.request.mode === "navigate") return caches.match("/");
      throw err;
    }
  })());
});
