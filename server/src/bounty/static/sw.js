// Bounty service worker: the app's own files from the cache, and push notifications. The API is never cached.
// CACHE is named after the files' content (web.py), so one worker serves one whole version, never a mix. A new one
// is fetched in the background and waits; lib/update.js in the page decides when to change over.
const CACHE = "bounty-__VERSION__";
// The app shell, precached so a repeat visit (or no network) starts instantly. Keep in step with the modules.
const SHELL = ["/", "/index.html", "/app.js", "/offer.html", "/offer.js", "/capture-queue.js", "/style.css", "/icon.svg",
  "/manifest.webmanifest", "/fonts/jetbrains-mono.woff2",
  "/components/detail.js", "/components/palette.js", "/components/quickAdd.js", "/components/quickLine.js", "/components/repeat.js",
  "/components/taskRow.js", "/components/taskMenu.js", "/components/gestures.js", "/lib/intake.js", "/components/templates.js", "/lib/actions.js", "/lib/api.js", "/lib/capture.js",
  "/lib/prefs.js", "/lib/router.js", "/lib/store.js", "/lib/ui.js",
  "/views/common.js", "/views/lists.js", "/views/needs.js", "/views/partner.js", "/views/board.js", "/views/focus.js", "/components/team.js", "/views/points.js",
  "/views/settings.js", "/views/settingsData.js", "/views/today.js", "/views/upcoming.js",
  "/lib/ai.js", "/components/assist.js", "/views/ai.js",
  "/components/taskExtras.js", "/views/activity.js",
  "/components/reminders.js",
  "/views/insights.js",
  "/components/layouts.js", "/lib/dnd.js", "/lib/select.js", "/views/filter.js",
  "/components/pickers.js", "/components/dock.js", "/lib/people.js",
  "/components/replan.js", "/components/comeback.js", "/components/work.js", "/components/avoidance.js",
  "/views/plan.js", "/views/allowance.js", "/components/bundles.js",
  "/lib/theme.js", "/views/themes.js", "/lib/markdown.js", "/views/guide.js",
  "/components/goal.js", "/components/guideCard.js", "/lib/hooks.js", "/lib/update.js"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL.map((u) => new Request(u, { cache: "no-cache" })))));
});

self.addEventListener("message", (e) => { if (e.data === "skipWaiting") self.skipWaiting(); });

self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin || url.pathname.startsWith("/api/")) return;
  if (SHELL.includes(url.pathname)) { // "/?text=..." (a share) is the same page as "/"
    e.respondWith(caches.open(CACHE).then((c) => c.match(url.pathname)).then((r) => r || fetch(e.request)));
  } else if (e.request.mode === "navigate") { // an invite link and the like: from the server; offline, the app
    e.respondWith(fetch(e.request).catch(() => caches.open(CACHE).then((c) => c.match("/")).then((r) => r || Response.error())));
  }
});

// A reminder carries {task, reminder, actions}: its buttons complete the task or snooze it from the notification.
// The calls go to /api from this origin with the session cookie, as the page's own do; no token is in the push.
// An overdue notice carries a "replan" button instead: it opens the task's re-plan sheet in the app.
const ACTIONS = { done: "Complete", snooze10: "Snooze 10 min", snooze60: "Snooze 1 h", replan: "Re-plan" };

self.addEventListener("push", (e) => {
  let data = {};
  try { data = e.data.json(); } catch { data = { title: "Bounty", body: e.data?.text() }; }
  const max = self.Notification?.maxActions ?? 2; // most browsers show 2: Complete and Snooze 10 min
  const actions = (data.task ? data.actions || [] : []).filter((a) => ACTIONS[a]).slice(0, max)
    .map((a) => ({ action: a, title: ACTIONS[a] }));
  e.waitUntil(self.registration.showNotification(data.title || "Bounty", {
    body: data.body || "", icon: "/icon.svg", badge: "/icon.svg", actions,
    tag: data.task ? `task-${data.task}` : undefined, renotify: Boolean(data.task),
    data: { url: data.url || "/", task: data.task || null, reminder: data.reminder || null },
  }));
});

async function call(path, body) {
  const r = await fetch(path, { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body || {}) });
  if (!r.ok) {
    let msg = `Error ${r.status}`;
    try { msg = (await r.json()).detail || msg; } catch { /* not json */ }
    throw Object.assign(new Error(msg), { status: r.status });
  }
}

function act(action, d) {
  if (action === "done") return call(`/api/tasks/${d.task}/done`);
  const minutes = action === "snooze60" ? 60 : 10;
  if (d.reminder) return call(`/api/reminders/${d.reminder}/snooze`, { minutes });
  // The default "due soon" reminder has no row of its own: snoozing it adds a one-off reminder.
  return call(`/api/tasks/${d.task}/reminders`, {
    kind: "absolute", at: new Date(Date.now() + minutes * 60000).toISOString(), idem_key: `snooze-${d.task}-${Date.now()}`,
  });
}

function openApp(url) {
  return self.clients.matchAll({ type: "window" }).then((cs) => {
    for (const c of cs) if ("focus" in c) { c.navigate(url); return c.focus(); }
    return self.clients.openWindow(url);
  });
}

self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  const d = e.notification.data || {};
  const url = d.url || "/";
  if (!e.action || !ACTIONS[e.action] || !d.task) { e.waitUntil(openApp(url)); return; }
  if (e.action === "replan") { e.waitUntil(openApp(`/#replan-${d.task}`)); return; }
  e.waitUntil(act(e.action, d).catch((err) => (err.status === 401 ? openApp("/")
    : self.registration.showNotification("Bounty", {
      body: `Couldn't ${e.action === "done" ? "complete" : "snooze"} that: ${err.message}`, icon: "/icon.svg", data: { url },
    }))));
});
