/* Service worker: sensacion de app nativa al navegar.
   - La API (/api/*) NUNCA se cachea: siempre red.
   - Navegaciones (HTML): red primero, cache de respaldo sin conexion.
   - Assets versionados (css/js/iconos, con ?v=): cache primero y
     revalidacion en segundo plano (stale-while-revalidate) para abrir
     modulos al instante; el cambio de ?v= pide la version nueva.
   Sube CACHE_NAME cuando cambies los assets para invalidar a los clientes. */
const CACHE_NAME = "erp-v29";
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
  const isNavigate = event.request.mode === "navigate";
  event.respondWith((async () => {
    const cache = await caches.open(CACHE_NAME);
    const hit = await cache.match(event.request, {ignoreSearch: false});
    if (!isNavigate && hit) {
      // stale-while-revalidate: servir ya, actualizar detras
      event.waitUntil(fetch(event.request).then((res) => {
        if (res && res.ok) cache.put(event.request, res.clone());
      }).catch(() => {}));
      return hit;
    }
    try {
      const res = await fetch(event.request);
      if (res && res.ok) cache.put(event.request, res.clone());
      return res;
    } catch (err) {
      if (hit) return hit;
      const loose = await cache.match(event.request, {ignoreSearch: true});
      if (loose) return loose;
      if (isNavigate) return cache.match("/");
      throw err;
    }
  })());
});
