// Bounty service worker: offline app shell and push notifications. The API is never cached.
const CACHE = "bounty-v7";
// The app shell, precached so a repeat visit (or no network) starts instantly. Keep in step with the modules.
const SHELL = ["/", "/index.html", "/app.js", "/offer.html", "/offer.js", "/capture-queue.js", "/style.css", "/icon.svg",
  "/manifest.webmanifest",
  "/components/detail.js", "/components/palette.js", "/components/quickAdd.js", "/components/repeat.js",
  "/components/taskRow.js", "/components/templates.js", "/lib/actions.js", "/lib/api.js", "/lib/capture.js",
  "/lib/prefs.js", "/lib/router.js", "/lib/store.js", "/lib/ui.js",
  "/views/common.js", "/views/lists.js", "/views/needs.js", "/views/points.js",
  "/views/settings.js", "/views/settingsData.js", "/views/today.js", "/views/upcoming.js",
  "/lib/ai.js", "/components/assist.js", "/views/ai.js",
  "/components/taskExtras.js", "/views/activity.js"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin || url.pathname.startsWith("/api/")) return;
  // network first, so a new version shows up right away; the cache covers offline
  e.respondWith(fetch(e.request).then((r) => {
    const copy = r.clone();
    caches.open(CACHE).then((c) => c.put(e.request, copy));
    return r;
  }).catch(() => caches.match(e.request).then((r) => r || caches.match("/"))));
});

self.addEventListener("push", (e) => {
  let data = {};
  try { data = e.data.json(); } catch { data = { title: "Bounty", body: e.data?.text() }; }
  e.waitUntil(self.registration.showNotification(data.title || "Bounty", {
    body: data.body || "", icon: "/icon.svg", badge: "/icon.svg", data: { url: data.url || "/" },
  }));
});

self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  const url = e.notification.data?.url || "/";
  e.waitUntil(self.clients.matchAll({ type: "window" }).then((cs) => {
    for (const c of cs) if ("focus" in c) { c.navigate(url); return c.focus(); }
    return self.clients.openWindow(url);
  }));
});
