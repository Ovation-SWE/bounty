// Bounty web app: the shell. Plain ES modules, no build step. All user text goes through textContent (h()).
//
//   lib/        api client, state and refresh loop, router, capture queue, helpers
//   components/ task rows, the detail pane, quick add, the command palette, the repeat picker
//   views/      Today, Upcoming, Browse and its lists, Needs you, Points, Settings
//
// Layout: a bottom tab bar on a phone; an icon rail from 640px; sidebar + list + detail pane from 1024px.

import { closeDetail, detailOpen, openDetail, refreshDetail } from "./components/detail.js";
import { openPalette } from "./components/palette.js";
import { openQuickAdd } from "./components/quickAdd.js";
import { loadAi } from "./lib/ai.js";
import { api, setLoggedOutHandler } from "./lib/api.js";
import { capture, setNeedsLogin, sync } from "./lib/capture.js";
import { applyPrefs } from "./lib/prefs.js";
import { go, link, parse, register, route, setHashHandler, setRouteHandler, show } from "./lib/router.js";
import { isMine, onChange, projectTree, refresh, reviewing, setAccount, startPolling, state, view } from "./lib/store.js";
import { $, fill, fmtPts, h, icon, toast } from "./lib/ui.js";
import activity from "./views/activity.js";
import { anytime, browse, finished, habits, inbox, project, tag } from "./views/lists.js";
import needs from "./views/needs.js";
import points from "./views/points.js";
import settings, { setSettingsHooks } from "./views/settings.js";
import today from "./views/today.js";
import upcoming from "./views/upcoming.js";
import insights from "./views/insights.js";

applyPrefs();
const VIEWS = { today, upcoming, browse, inbox, anytime, project, tag, finished, habits, needs, points, settings, activity, insights };
for (const [n, v] of Object.entries(VIEWS)) register(n, v);

// --- auth ---------------------------------------------------------------------------------------------

let authMode = "login";
async function showAuth() {
  $("#app").hidden = true;
  $("#auth").hidden = false;
  const hello = await fetch("/api/hello").then((r) => r.json()).catch(() => ({}));
  authMode = hello.needsSetup ? "setup" : "login";
  $("#authHint").textContent = hello.needsSetup
    ? "Welcome. Create the first account: you'll be the admin, and can add other members later."
    : "Log in to your Bounty.";
  $("#authBtn").textContent = hello.needsSetup ? "Create account" : "Log in";
  $("#authForm [name=password]").autocomplete = hello.needsSetup ? "new-password" : "current-password";
  $("#authForm [name=name]").focus();
}
setLoggedOutHandler(showAuth);
setNeedsLogin(showAuth);

$("#authForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = new FormData(e.target);
  try {
    await api("POST", authMode === "setup" ? "/api/setup" : "/api/login",
      { name: f.get("name"), password: f.get("password"), ...(authMode === "login" ? { label: "web" } : {}) });
    $("#authErr").textContent = "";
    e.target.reset();
    await start();
  } catch (err) {
    $("#authErr").textContent = err.message;
  }
});

setSettingsHooks({
  logout: async () => { await api("POST", "/api/logout"); state.me = null; await showAuth(); },
  restart: () => start(),
});

// --- navigation chrome --------------------------------------------------------------------------------

function navItems() {
  return [
    ...(isMine() ? [["inbox", "Inbox", "inbox", "inbox"]] : []),
    ["today", "Today", "today", "today"],
    ["upcoming", "Upcoming", "upcoming", "upcoming"],
    ["needs", "Needs you", "bell", "needsYou"],
    ["browse", "Browse", "browse", null],
    ["points", "Points", "points", null],
  ];
}

function drawChrome() {
  const c = state.summary?.counts || {};
  const cur = route().name;
  const badge = (key) => (key && c[key] ? h("span", { class: `count${key === "needsYou" ? " hot" : ""}` }, String(c[key])) : null);

  // sidebar: destinations, then projects and tags
  const sideLink = (name, label, ic, key, arg = null) => h("a", {
    href: link(name, arg), class: `side-link${cur === name && (route().arg || null) === arg ? " on" : ""}`, title: label,
    "aria-current": cur === name && (route().arg || null) === arg ? "page" : null,
  }, icon(ic), h("span", { class: "label" }, label), typeof key === "number" ? h("span", { class: "count" }, String(key)) : badge(key));
  const projCount = (p) => state.tasks.filter((t) => t.status === "open" && t.projectId === p.id).length || null;
  const tree = projectTree();
  fill($("#sideNav"),
    ...navItems().filter(([n]) => n !== "browse").map(([n, l, ic, k]) => sideLink(n, l, ic, k)),
    sideLink("habits", "Habits", "flame"), sideLink("insights", "Insights", "chart"), sideLink("finished", "Finished", "check"),
    tree.length ? h("h2", { class: "side-head label" }, "Projects") : null,
    ...tree.map(({ project: p, depth }) => {
      const a = sideLink("project", p.name, "folder", projCount(p), p.name);
      if (depth) a.style.paddingLeft = `${0.75 + depth}rem`;
      return a;
    }),
    state.facets.tags.length ? h("h2", { class: "side-head label" }, "Labels") : null,
    ...state.facets.tags.slice(0, 30).map((t) => sideLink("tag", `#${t}`, "hash", null, t)),
    h("span", { class: "spacer" }),
    sideLink("settings", "Settings", "gear"));

  // phone tab bar: five items, add in the middle
  const tab = (name, label, ic, key) => h("a", { href: `#${name}`, class: `tab${cur === name ? " on" : ""}`,
    "aria-current": cur === name ? "page" : null }, icon(ic), h("span", {}, label), badge(key));
  $("#tabbar").replaceChildren(
    tab("today", "Today", "today", "overdue"), tab("upcoming", "Upcoming", "upcoming"),
    h("button", { type: "button", class: "tab add", "aria-label": isMine() ? "Add a task" : "Offer a task", onclick: () => openQuickAdd() }, icon("plus")),
    tab("browse", "Browse", "browse", isMine() ? "inbox" : null), tab("points", "Points", "points"));

  const w = state.summary?.wallet;
  const who = reviewing();
  if (w) {
    $("#balance").textContent = fmtPts(w.balance);
    $("#balance").classList.toggle("neg", w.balance <= 0);
    $("#wallet").title = (who ? `${who.name}'s points` : "Your points") + (!w.canSpend ? ": out of points, apps are locked"
      : w.pending ? ` (${fmtPts(w.pending)} awaiting review)` : "");
  }
  drawSwitcher();
  $("#bellCount").hidden = !c.needsYou;
  $("#bellCount").textContent = c.needsYou || "";
  $("#bell").setAttribute("aria-label", c.needsYou ? `Needs you: ${c.needsYou}` : "Needs you");
  $("#projectList").replaceChildren(...state.facets.projects.map((p) => h("option", { value: p })));
}

// A reviewer can switch to the lists of a member they review: the same screens, read and reviewed as theirs.
function drawSwitcher() {
  const sel = $("#viewing");
  const rs = state.account?.reviewees || [];
  sel.hidden = !rs.length;
  document.body.classList.toggle("reviewing", !isMine());
  if (!rs.length) return;
  const opts = [[state.me.id, "My lists"], ...rs.map((m) => [m.id, `${m.name}'s lists`])];
  if (sel.options.length !== opts.length || [...sel.options].some((o, i) => Number(o.value) !== opts[i][0])) {
    sel.replaceChildren(...opts.map(([id, label]) => h("option", { value: String(id) }, label)));
  }
  sel.value = String(state.viewing);
}
$("#viewing").addEventListener("change", async (e) => {
  closeDetail();
  view(Number(e.target.value));
  drawChrome();
  await refresh(true).catch((err) => toast(err.message));
  const r = route();
  if (!isMine() && r.name === "inbox") go("today", null, { replace: true });
  else render(VIEWS[r.name], r.name, r.arg);
});

$("#sideAdd").append(icon("plus"), h("span", { class: "label" }, "Add task"));
$("#sideAdd").addEventListener("click", () => openQuickAdd());
$("#searchBtn").append(icon("search"));
$("#searchBtn").addEventListener("click", () => openPalette());
$("#bell").prepend(icon("bell"));
$("#back").append(icon("back"));
$("#collapse").append(icon("sidebar"));
$("#collapse").addEventListener("click", () => toggleRail());
$("#scrim").addEventListener("click", () => closeDetail());

function toggleRail(force) {
  const on = document.body.classList.toggle("rail", force);
  try { localStorage.setItem("bountyRail", on ? "1" : ""); } catch { /* fine */ }
}
try { if (localStorage.getItem("bountyRail")) document.body.classList.add("rail"); } catch { /* fine */ }

// --- rendering the current view ----------------------------------------------------------------------

let cleanup = null, renderSeq = 0;
async function render(view, name, arg, { keepScroll = false } = {}) {
  if (!view || !state.me) return;
  const mine = ++renderSeq;
  const main = $("#view");
  const y = keepScroll ? window.scrollY : 0;
  cleanup?.();
  cleanup = null;
  $("#viewTitle").textContent = view.title(arg);
  document.title = `${view.title(arg)} · Bounty`;
  const back = view.back?.(arg) || (["project", "tag", "anytime", "inbox", "habits", "finished"].includes(name) ? "#browse" : null);
  $("#back").hidden = !back;
  if (back) $("#back").href = back;
  drawChrome();
  try {
    const target = h("div");
    const c = await view.render(target, arg);
    if (mine !== renderSeq) return; // a newer navigation won
    main.replaceChildren(...target.childNodes);
    cleanup = typeof c === "function" ? c : null;
  } catch (e) {
    if (mine === renderSeq) main.replaceChildren(h("p", { class: "empty" }, e instanceof TypeError ? "Can't reach Bounty right now." : e.message));
  }
  window.scrollTo(0, keepScroll ? y : 0);
}

setRouteHandler((view, name, arg) => {
  if (!view) return go("today", null, { replace: true });
  if (!matchMedia("(min-width: 1024px)").matches) closeDetail();
  render(view, name, arg);
});
setHashHandler((p) => {
  if (p.name) show(p.name, p.arg);
  if (p.open?.add) { history.replaceState(null, "", link(route().name || "today")); openQuickAdd(); }
  if (p.open?.task) openDetail({ taskId: p.open.task }).catch((e) => toast(e.message));
});

onChange((what) => {
  if (!state.me) return;
  drawChrome();
  if (what === "data") {
    const r = route();
    // Don't redraw under someone's typing (settings forms, the inbox points box).
    const a = document.activeElement;
    const typing = a && $("#view").contains(a) && a.matches("input, textarea, select");
    if (r.name !== "settings" && !typing) render(VIEWS[r.name], r.name, r.arg, { keepScroll: true });
    refreshDetail();
  }
});

// --- keyboard -----------------------------------------------------------------------------------------

let gPending = 0;
document.addEventListener("keydown", (e) => {
  if (!state.me || $("#app").hidden) return;
  const typing = e.target.closest?.("input, textarea, select, [contenteditable]");
  const mod = e.ctrlKey || e.metaKey;
  if (mod && !e.shiftKey && !e.altKey && e.key.toLowerCase() === "k") { e.preventDefault(); openPalette(); return; }
  if (document.querySelector("dialog[open]")) return;
  if (e.key === "Escape" && detailOpen()) { closeDetail(); return; }
  if (typing || mod || e.altKey) return;
  if (gPending && Date.now() - gPending < 1200) {
    gPending = 0;
    const dest = { t: "today", u: "upcoming", n: "needs", b: "browse", p: "points", s: "settings", i: "inbox", h: "habits", f: "finished" }[e.key];
    if (dest) { e.preventDefault(); go(dest); }
    return;
  }
  if (e.key === "g") { gPending = Date.now(); return; }
  if (e.key === "q" || e.key === "c") { e.preventDefault(); openQuickAdd(); }
  else if (e.key === "/") { e.preventDefault(); openPalette(); }
  else if (e.key === "[") toggleRail();
  else if (e.key === "?") showKeys();
  else if (e.key === "j" || e.key === "k") moveSelection(e.key === "j" ? 1 : -1);
  else if ((e.key === "e" || e.key === "Enter") && document.activeElement?.closest?.(".task")) {
    const id = Number(document.activeElement.closest(".task").dataset.id);
    if (id) { e.preventDefault(); openDetail({ taskId: id, focus: "title" }); }
  }
});

function moveSelection(step) {
  const rows = [...document.querySelectorAll("#view .task .body")];
  if (!rows.length) return;
  const i = rows.indexOf(document.activeElement);
  rows[Math.max(0, Math.min(rows.length - 1, i < 0 ? 0 : i + step))].focus();
}

function showKeys() {
  const rows = [["q or c", "Add a task"], ["/ or ⌘K", "Search and commands"], ["g then t / u / n / b / p / i", "Go to Today, Upcoming, Needs you, Browse, Points, Inbox"],
    ["j / k", "Move between tasks"], ["e or Enter", "Open the task"], ["Esc", "Close"], ["[", "Collapse the sidebar"]];
  const d = h("dialog", { class: "ask" }, h("form", { method: "dialog" }, h("h3", {}, "Keyboard shortcuts"),
    h("dl", { class: "facts keys" }, rows.flatMap(([k, v]) => [h("dt", {}, h("kbd", {}, k)), h("dd", {}, v)])),
    h("div", { class: "row end" }, h("button", { class: "primary" }, "Done"))));
  d.addEventListener("close", () => d.remove());
  document.body.append(d);
  d.showModal();
}

// --- start --------------------------------------------------------------------------------------------

async function takeShared() {
  const q = new URLSearchParams(location.search);
  const text = ["title", "text", "url"].map((k) => (q.get(k) || "").trim()).filter(Boolean).join(" ");
  if (!text) return;
  history.replaceState(null, "", "/#today");
  await capture(text);
}

async function start() {
  try {
    const me = await api("GET", "/api/me");
    setAccount(me);
    localStorage.setItem("bountyMe", JSON.stringify(me));
  } catch (e) {
    // Can't reach the server (not logged out): carry on as the last known user so capture still works.
    const cached = e instanceof TypeError ? JSON.parse(localStorage.getItem("bountyMe") || "null") : null;
    if (!cached) return;
    setAccount(cached);
  }
  $("#auth").hidden = true;
  $("#app").hidden = false;
  document.body.dataset.role = state.me.role;
  await refresh(true).catch(() => {});
  startPolling();
  // Repeats and reminders follow each member's own timezone; save this device's the first time.
  api("GET", "/api/settings").then((s) => s.timezone || api("PATCH", "/api/settings", { timezone: Intl.DateTimeFormat().resolvedOptions().timeZone }))
    .catch(() => {});
  sync().catch(() => {});
  loadAi(); // AI buttons appear only once the server says a key is set
  takeShared().catch(() => {});
  const p = parse(location.hash);
  // Someone who only reviews (nothing of their own yet) starts where their decisions are.
  const reviewerOnly = state.account.reviewees.length && !state.summary?.counts.open;
  const name = p.name || (reviewerOnly ? "needs" : "today");
  go(name, p.arg, { replace: true });
  if (p.open?.add) openQuickAdd();
  if (p.open?.task) openDetail({ taskId: p.open.task }).catch(() => {});
}

if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible" && state.me) { sync().catch(() => {}); refresh().catch(() => {}); }
});
start();
