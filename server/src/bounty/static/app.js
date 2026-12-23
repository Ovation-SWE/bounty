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
import { openReplan } from "./components/replan.js";
import { laterMenu } from "./components/taskRow.js";
import { initDrag, place } from "./lib/dnd.js";
import { initTaskMenu } from "./components/taskMenu.js";
import { initIntake } from "./lib/intake.js";
import { nudgeDue, stepPoints } from "./lib/actions.js";
import { actions as bulkActions, clearSelection, initSelect, selecting, selectedIds, siblings, toggle } from "./lib/select.js";
import { loadAi } from "./lib/ai.js";
import { api, setLoggedOutHandler } from "./lib/api.js";
import { capture, setNeedsLogin, sync } from "./lib/capture.js";
import { applyPrefs, prefs, setPref } from "./lib/prefs.js";
import { go, link, parse, register, route, setHashHandler, setRouteHandler, show } from "./lib/router.js";
import { hooks } from "./lib/hooks.js";
import { watchForUpdates } from "./lib/update.js";
import { clearState, onChange, projectArg, projectCounts, projectTree, refresh, restore, setAccount, setOtherAccountHandler, startPolling, state } from "./lib/store.js";
import { $, announce, dayKey, fill, fmtPts, h, icon, runToastAction, showModal, toast } from "./lib/ui.js";
import { all, anytime, browse, finished, habits, inbox, project, tag } from "./views/lists.js";
import { filter, query, search } from "./views/filter.js";
import today from "./views/today.js";
import upcoming from "./views/upcoming.js";
import { tourBar } from "./components/guideCard.js";
import { checkComeback } from "./components/comeback.js";

applyPrefs();
initSelect();
initDrag();
initTaskMenu();
initIntake((text) => openQuickAdd(text));
// The lists are here from the start; the other screens load when first opened, or once the page has nothing to do.
const VIEWS = { today, upcoming, browse, inbox, all, anytime, project, tag, finished, habits, filter, query, search };
const LATER = {
  needs: () => import("./views/needs.js"), partner: () => import("./views/partner.js"),
  board: () => import("./views/board.js"), focus: () => import("./views/focus.js"),
  points: () => import("./views/points.js"), settings: () => import("./views/settings.js"),
  activity: () => import("./views/activity.js"), insights: () => import("./views/insights.js"),
  plan: () => import("./views/plan.js"), allowance: () => import("./views/allowance.js"),
  guide: () => import("./views/guide.js"),
};
for (const n of [...Object.keys(VIEWS), ...Object.keys(LATER)]) register(n, n);
const load = async (name) => (VIEWS[name] ||= (await LATER[name]()).default);
async function loadRest() {
  for (const n of Object.keys(LATER)) {
    await new Promise((ok) => (window.requestIdleCallback ? requestIdleCallback(ok, { timeout: 5000 }) : setTimeout(ok, 200)));
    await load(n).catch(() => {});
  }
}

// --- auth ---------------------------------------------------------------------------------------------

// Four ways in: `setup` (the first account, the admin), `login`, `signup` (a member's own account, when the admin
// allows it: anyone, or whoever has a join link, #join=bty_join_...) and `reset` (a new password, with a reset link
// from the admin, #reset=bty_reset_...). `adding`: logging in to another account while staying in this one.
let authMode = "login";
let hello = {};
let joinToken = null;
let joinFrom = null;
let resetToken = null;
let adding = false;
{
  const m = /^#join=(bty_join_[\w-]+)/.exec(location.hash);
  if (m) { joinToken = m[1]; history.replaceState(null, "", location.pathname + location.search); }
  const r = /^#reset=(bty_reset_[\w-]+)/.exec(location.hash);
  if (r) { resetToken = r[1]; history.replaceState(null, "", location.pathname + location.search); }
}

const AUTH = {
  setup: { btn: "Create account", hint: () => "Welcome. Create the first account: you'll be the admin, and others can join later." },
  login: { btn: "Log in", hint: () => (adding ? "Log in to another account. You stay signed in to this one, and can switch in Settings › Account."
    : "Log in to your Bounty. Forgot your password? Ask the admin for a reset link.") },
  reset: { btn: "Set password", hint: () => "Choose a new password. You'll be signed out everywhere else." },
  signup: { btn: "Create account", hint: () => (joinFrom ? `${joinFrom} invited you to Bounty. ` : "Welcome. ")
    + "Pick a name and password: you'll have your own tasks and points." },
};

function setAuthMode(mode, hint) {
  authMode = mode;
  const fresh = mode !== "login";
  $("#authHint").textContent = hint || AUTH[mode].hint();
  $("#authBtn").textContent = AUTH[mode].btn;
  $("#authForm [name=password]").autocomplete = fresh ? "new-password" : "current-password";
  $("#authForm [name=name]").readOnly = mode === "reset";
  $("#authCancel").hidden = !adding;
  $("#authConfirm").hidden = !fresh;
  $("#authForm [name=confirm]").required = fresh;
  $("#authErr").textContent = "";
  // Sign-up is offered from the login screen when anyone may join, or when this visit came with a join link.
  const canSignUp = !hello.needsSetup && hello.signup !== "closed" && (hello.signup === "open" || joinFrom !== null);
  const sw = $("#authSwitch");
  sw.hidden = mode === "setup" || mode === "reset" || !canSignUp;
  sw.textContent = mode === "signup" ? "I have an account: log in" : "New here? Create an account";
  $("#authForm [name=name]").focus();
}

async function showAuth() {
  $("#app").hidden = true;
  $("#auth").hidden = false;
  hello = await fetch("/api/hello").then((r) => r.json()).catch(() => ({}));
  if (hello.needsSetup) return setAuthMode("setup");
  if (resetToken) {
    const got = await fetch(`/api/password/reset/${encodeURIComponent(resetToken)}`).then((r) => r.json()).catch(() => ({}));
    if (got.valid) { $("#authForm [name=name]").value = got.name; return setAuthMode("reset", `Choose a new password for ${got.name}. You'll be signed out everywhere else.`); }
    resetToken = null;
    return setAuthMode("login", "That reset link has been used or has expired. Ask the admin for a new one.");
  }
  if (joinToken && joinFrom === null) {
    const got = await fetch(`/api/signup/${encodeURIComponent(joinToken)}`).then((r) => r.json()).catch(() => ({}));
    if (got.valid) { joinFrom = got.from || ""; return setAuthMode("signup"); }
    joinToken = null;
    return setAuthMode("login", "That join link has been used, has expired or was turned off. Ask for a new one, or log in.");
  }
  setAuthMode(joinFrom !== null ? "signup" : "login");
}
/** The session is over: nothing of this member stays on the screen or on the device. */
function loggedOut() {
  state.me = null;
  clearState();
  return showAuth();
}
setLoggedOutHandler(loggedOut);
setNeedsLogin(loggedOut);
setOtherAccountHandler(() => start());

$("#authSwitch").addEventListener("click", () => setAuthMode(authMode === "signup" ? "login" : "signup"));

$("#authForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = new FormData(e.target);
  if (authMode !== "login" && f.get("password") !== f.get("confirm")) {
    $("#authErr").textContent = "The two passwords don't match.";
    return;
  }
  const body = authMode === "reset" ? { token: resetToken, password: f.get("password") }
    : { name: f.get("name"), password: f.get("password") };
  const path = { setup: "/api/setup", login: "/api/login", signup: "/api/signup", reset: "/api/password/reset" }[authMode];
  if (authMode === "login") Object.assign(body, { label: "web", keep: adding });
  if (authMode === "signup") Object.assign(body, { label: "web", join: joinToken, keep: adding });
  try {
    await api("POST", path, body);
    $("#authErr").textContent = "";
    e.target.reset();
    $("#authForm [name=name]").readOnly = false;
    joinToken = null; joinFrom = null; resetToken = null; adding = false;
    await start();
  } catch (err) {
    $("#authErr").textContent = err.message;
  }
});

$("#authCancel").addEventListener("click", () => { adding = false; start(); });

Object.assign(hooks, {
  logout: async () => {
    await sync().catch(() => {});
    const r = await api("POST", "/api/logout");
    state.me = null;
    clearState();
    if (r?.switchedTo) { toast(`Switched to ${r.switchedTo.name}`); await start(); } else await showAuth();
  },
  restart: () => start(),
  addAccount: async () => { await sync().catch(() => {}); adding = true; await showAuth(); },
  flush: () => sync().catch(() => {}),
});

// --- navigation chrome --------------------------------------------------------------------------------

function navItems() {
  return [
    ["inbox", "Inbox", "inbox", "inbox"],
    ["today", "Today", "today", "today"],
    ["upcoming", "Upcoming", "upcoming", "upcoming"],
    ["all", "All tasks", "list", "all"],
    ["needs", "Needs you", "bell", "needsYou"],
    ["browse", "Browse", "browse", null],
    ["points", "Points", "points", null],
  ];
}

let chromeKey = null;
function drawChrome() {
  const key = `${state.version} ${link(route().name, route().arg)}`;
  if (key === chromeKey) return; // the same state on the same screen draws the same
  chromeKey = key;
  const per = projectCounts();
  const c = state.summary?.counts || {};
  const cur = route().name;
  const sr = (t) => h("span", { class: "sr-only" }, t); // so a link reads "Today, 2", not "Today2"
  // The inbox holds every task without a project plus the captured lines; "all" every open task and line.
  const loose = per.get(null) || 0;
  const openCount = [...per.values()].reduce((a, n) => a + n, 0);
  const lines = c.inbox || 0;
  const counts = { ...c, lines, inbox: loose + lines, all: openCount + lines };
  // No red counter for what's overdue: a calm one (a lapse shouldn't make the app something to avoid opening).
  const badge = (key) => (key && counts[key] ? h("span", { class: `count${key === "needsYou" ? " hot" : key === "overdue" ? " calm" : ""}` }, sr(key === "overdue" ? ", overdue " : ", "), String(counts[key])) : null);

  // sidebar: destinations, then projects and tags
  const sideLink = (name, label, ic, key, arg = null) => h("a", {
    href: link(name, arg), class: `side-link${cur === name && (route().arg || null) === arg ? " on" : ""}`, title: label,
    "aria-current": cur === name && (route().arg || null) === arg ? "page" : null,
  }, icon(ic), h("span", { class: "label" }, label), typeof key === "number" ? h("span", { class: "count" }, sr(", "), String(key)) : badge(key));
  const tree = projectTree();
  const favFilters = (state.structure.filters || []).filter((f) => f.favorite);
  fill($("#sideNav"),
    ...navItems().filter(([n]) => n !== "browse").map(([n, l, ic, k]) => sideLink(n, l, ic, k)),
    sideLink("habits", "Habits", "flame"), sideLink("insights", "Insights", "chart"), sideLink("finished", "Finished", "check"),
    state.account?.partner || state.account?.partnerOf?.length ? sideLink("partner", "Partner", "people", "partnerNew") : null,
    sideLink("board", "Board", "points", "board"),
    sideLink("focus", "Focus together", "play", "focus"),
    sideLink("guide", "Guide", "book", "guideNew"),
    state.summary?.allowance ? sideLink("allowance", "Allowance", "clock", state.summary.allowance.remainingMin) : null,
    tree.length ? h("h2", { class: "side-head label" }, "Projects") : null,
    ...tree.map(({ project: p, depth }) => {
      const a = sideLink("project", p.name, p.shared ? "people" : "folder", per.get(p.id) || null, projectArg(p));
      if (depth) a.style.paddingLeft = `${0.75 + depth}rem`;
      a.dataset.drop = `project:${p.id}`; // drag a task here to move it
      return a;
    }),
    favFilters.length ? h("h2", { class: "side-head label" }, "Filters") : null,
    ...favFilters.map((f) => sideLink("filter", f.name, "filter", null, String(f.id))),
    state.facets.tags.length ? h("h2", { class: "side-head label" }, "Labels") : null,
    ...state.facets.tags.slice(0, 30).map((t) => sideLink("tag", `#${t}`, "hash", null, t)),
    h("span", { class: "spacer" }),
    sideLink("settings", "Settings", "gear"));

  // phone tab bar: five items, add in the middle
  const tab = (name, label, ic, key) => h("a", { href: `#${name}`, class: `tab${cur === name ? " on" : ""}`,
    "aria-current": cur === name ? "page" : null }, icon(ic), h("span", {}, label), badge(key));
  $("#tabbar").replaceChildren(
    tab("today", "Today", "today", "overdue"), tab("upcoming", "Upcoming", "upcoming"),
    h("button", { type: "button", class: "tab add", "aria-label": "Add a task", title: "Add a task (or drag onto a day or project)",
      "data-add-ball": "", onclick: () => openQuickAdd() }, icon("plus")),
    tab("browse", "Browse", "browse", "lines"), tab("points", "Points", "points"));

  const w = state.summary?.wallet;
  if (w) {
    $("#balance").textContent = fmtPts(w.balance);
    $("#balance").classList.toggle("neg", w.balance <= 0);
    const al = state.summary.allowance;
    $("#wallet").title = "Your points" + (al ? "" : !w.canSpend ? ": out of points, apps are locked" : "")
      + (al ? `. ${al.remainingMin} min of app time left today` : "");
    $("#sbBalance").textContent = fmtPts(w.balance);
    $("#sbWallet").classList.toggle("neg", w.balance <= 0);
    $("#sbWallet").title = $("#wallet").title;
  }
  // the status bar's middle cell: what needs attention, in words (never colour alone)
  const st = [w && !w.canSpend ? (w.balance < 0 ? "[debt] apps locked" : "[locked] earn points to unlock apps") : null,
    c.overdue ? `${c.overdue} overdue` : null, c.needsYou ? `${c.needsYou} needs you` : null].filter(Boolean);
  $("#sbState").hidden = !st.length;
  $("#sbState").textContent = st.join(" · ");
  $("#sbState").classList.toggle("hot", Boolean(c.overdue || (w && !w.canSpend)));
  $("#bellCount").hidden = !c.needsYou;
  $("#bellCount").textContent = c.needsYou || "";
  $("#bell").setAttribute("aria-label", c.needsYou ? `Needs you: ${c.needsYou}` : "Needs you");
  $("#projectList").replaceChildren(...state.facets.projects.map((p) => h("option", { value: p })));
}


$("#sideAdd").append(icon("plus"), h("span", { class: "label" }, "Add task", h("span", { class: "kc", "aria-hidden": "true" }, " [q]")));
$("#helpBtn").addEventListener("click", () => showKeys());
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
// What was last focused in the view (its row's id, or "view") and that row's place in the list, to come back to
// after a redraw: the same task, or the one now in its place (a finished task leaves the list).
let viewFocus = null, viewFocusAt = -1;
const viewRows = () => [...document.querySelectorAll("#view .task[data-id] > .body")];
document.addEventListener("focusin", (e) => {
  viewFocus = $("#view").contains(e.target) ? (e.target.closest("#view [id]")?.id || "view") : null;
  viewFocusAt = viewFocus ? viewRows().indexOf(e.target.closest(".task")?.querySelector(":scope > .body")) : -1;
});
document.addEventListener("pointerdown", () => { viewFocus = null; }, true); // a click elsewhere: nothing to restore

/** The first row on the screen and where it is, so that a redraw can put the page back under the reader's eyes even
 *  if something above it came or went. */
function anchor() {
  if (window.scrollY < 1) return null;
  const box = $("#view").getBoundingClientRect();
  const top = $("header.top").getBoundingClientRect().bottom;
  for (let y = Math.max(top, 0) + 8; y < innerHeight; y += 24) {
    const row = document.elementFromPoint(box.left + box.width / 2, y)?.closest("#view [id]");
    if (row) return { id: row.id, top: row.getBoundingClientRect().top };
  }
  return null;
}

/** Rows off the screen aren't laid out (style.css: content-visibility), so a new row stands in at a guessed height
 *  until it's near. Give it the height its old self had, or everything below would shift as the guesses are made good. */
function keepSizes(nodes) {
  const tall = new Map();
  for (const el of $("#view").querySelectorAll(".task[id]")) tall.set(el.id, el.clientHeight);
  for (const n of nodes) {
    for (const el of n.querySelectorAll?.(".task[id]") || []) {
      if (tall.get(el.id)) el.style.containIntrinsicHeight = `auto ${tall.get(el.id)}px`;
    }
  }
}

let last = null; // {name, key}: what's on the page, and the state it was drawn from
const stateKey = () => `${state.version} ${dayKey(new Date())}`;

async function render(name, arg, { keepScroll = false } = {}) {
  if (!name || !state.me) return;
  const mine = ++renderSeq;
  const main = $("#view");
  drawChrome();
  tourBar(name); // while trying something from the guide: a way back to the part
  let c = null, at = null, y = 0;
  const swap = (...nodes) => {
    y = keepScroll ? window.scrollY : 0;
    at = keepScroll ? anchor() : null;
    cleanup?.();
    cleanup = typeof c === "function" ? c : null;
    if (at) keepSizes(nodes);
    main.replaceChildren(...nodes);
  };
  try {
    const view = VIEWS[name] || await load(name);
    if (mine !== renderSeq) return;
    $("#viewTitle").textContent = view.title(arg);
    document.title = `${view.title(arg)} · Bounty`;
    const back = view.back?.(arg) || (["project", "tag", "anytime", "inbox", "all", "habits", "finished"].includes(name) ? "#browse" : null);
    $("#back").hidden = !back;
    if (back) $("#back").href = back;
    const key = stateKey();
    const target = h("div");
    c = await view.render(target, arg, { again: keepScroll });
    if (mine !== renderSeq) { if (typeof c === "function") c(); return; } // a newer navigation won
    swap(...target.childNodes);
    last = { name, key };
    // Keep keyboard focus from falling to the page when the list under it is redrawn (or a dialog that opened from
    // it closes): back to the same task, else to the view itself, so Tab carries on from here.
    const a = document.activeElement;
    if ((!a || a === document.body) && (viewFocus || !keepScroll)) {
      const again = viewFocus && viewFocus !== "view" ? document.getElementById(viewFocus) : null;
      const rows = viewRows();
      const near = viewFocusAt >= 0 && rows.length ? rows[Math.min(viewFocusAt, rows.length - 1)] : null;
      (again?.querySelector(":scope > .body") || again || near || main).focus({ preventScroll: true });
    }
  } catch (e) {
    if (mine !== renderSeq) return;
    last = null;
    swap(h("p", { class: "empty" }, e instanceof TypeError ? "Can't reach Bounty right now." : e.message));
  }
  const row = at && document.getElementById(at.id);
  window.scrollTo(0, row ? window.scrollY + row.getBoundingClientRect().top - at.top : y);
}

// Views drawn from the state alone, all of it covered by state.version: the same version draws the same page.
const PURE = new Set(["today", "upcoming", "browse", "anytime", "tag"]);
let owed = null;
/** Draw the current view again. Not while a task is being dragged or its menu is open: then as soon as that's over. */
function redraw() {
  clearTimeout(owed);
  owed = null;
  if (document.body.classList.contains("is-dragging") || document.querySelector("#view .later-menu")) { owed = setTimeout(redraw, 250); return; }
  const r = route();
  // Don't redraw under someone's typing (settings forms, the inbox points box).
  const a = document.activeElement;
  const typing = a && $("#view").contains(a) && a.matches("input, textarea, select");
  if (r.name === "settings" || typing) return;
  if (PURE.has(r.name) && last?.name === r.name && last.key === stateKey()) return;
  render(r.name, r.arg, { keepScroll: true });
}

// A view that asks the server itself can't show a change before it's there; a task that left the lists can go though.
let had = new Set();
function hideGone() {
  const now = new Set(state.tasks.map((t) => t.id));
  for (const el of document.querySelectorAll("#view .task[data-id]")) {
    const id = Number(el.dataset.id);
    if (now.has(id)) el.hidden = false; else if (had.has(id)) el.hidden = true;
  }
}

setRouteHandler((view, name, arg) => {
  if (!view) return go("today", null, { replace: true });
  if (!matchMedia("(min-width: 1024px)").matches) closeDetail();
  clearSelection();
  render(name, arg);
});
setHashHandler((p) => {
  if (p.name) show(p.name, p.arg);
  if (p.open?.add) { history.replaceState(null, "", link(route().name || "today")); openQuickAdd(); }
  if (p.open?.task) openDetail({ taskId: p.open.task }).catch((e) => toast(e.message));
  if (p.open?.replan) { history.replaceState(null, "", link(route().name || "today")); openReplan(p.open.replan).catch((e) => toast(e.message)); }
});

let widgetRev = null;  // the Android home-screen widget: refreshed when the data really moved (summary.rev)
onChange((what) => {
  if (!state.me || $("#app").hidden) return;
  drawChrome();
  if (window.BountyAndroid?.refreshWidget && state.summary?.rev != null && state.summary.rev !== widgetRev) {
    if (widgetRev !== null) window.BountyAndroid.refreshWidget();
    widgetRev = state.summary.rev;
  }
  if (what === "local" && !VIEWS[route().name]?.local) hideGone();
  else if (what !== "summary") redraw();
  if (what === "data") {
    had = new Set(state.tasks.map((t) => t.id));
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
  if (e.key === "Escape" && selecting()) { clearSelection(); return; }
  if (typing || mod) return;
  // WCAG 2.1.4: single-character shortcuts can be switched off (the Keys dialog); Enter, Esc, Delete and arrows stay.
  if (e.key.length === 1 && !e.altKey && prefs().singleKeys === false) return;
  if (e.altKey) { taskKeys(e); return; }
  if (gPending && Date.now() - gPending < 1200) {
    gPending = 0;
    if (["1", "2", "3"].includes(e.key)) { e.preventDefault(); focusPane(Number(e.key)); return; }
    const dest = { t: "today", u: "upcoming", n: "needs", b: "browse", p: "points", s: "settings", i: "inbox", a: "all", h: "habits", f: "finished", g: "guide" }[e.key];
    if (dest) { e.preventDefault(); go(dest); }
    return;
  }
  if (e.key === "g") { gPending = Date.now(); return; }
  if (taskKeys(e)) return;
  if (e.key === "z" && runToastAction()) { e.preventDefault(); return; }
  if (e.key === "q" || e.key === "c") { e.preventDefault(); openQuickAdd(); }
  else if (e.key === "/") { e.preventDefault(); openPalette(); }
  else if (e.key === "[") toggleRail();
  else if (e.key === "?") showKeys();
  else if (e.key === "j" || e.key === "k") moveSelection(e.key === "j" ? 1 : -1);
  // Enter on the row's own buttons (the circle, the fold) does what they do; e opens the task from anywhere in its row.
  else if ((e.key === "e" || (e.key === "Enter" && !document.activeElement.matches("button, a, input, select"))) && document.activeElement?.closest?.(".task")) {
    const id = Number(document.activeElement.closest(".task").dataset.id);
    if (id) { e.preventDefault(); openDetail({ taskId: id, focus: "title" }); }
  }
});

// Keys on the focused task (or on the selection): x select, m move, d date, 1-4 priority, Alt+Up/Down reorder,
// Delete delete. The same actions as the bulk bar and drag and drop, for the keyboard.
function taskKeys(e) {
  // A calendar chip is a task too: m, d, 1-4 and Delete work on it (the keyboard's way to drag it to another day).
  const li = document.activeElement?.closest?.("#view .task[data-id], #view .cal-chip[data-id]");
  const chip = li?.matches(".cal-chip");
  const id = li ? Number(li.dataset.id) : null;
  const ids = selecting() ? selectedIds() : id ? [id] : [];
  const go_ = (fn) => { e.preventDefault(); fn().catch((err) => toast(err.message)); return true; };
  if (e.key === "x" && id && !chip) { e.preventDefault(); toggle(id); return true; }
  if (!ids.length) return false;
  if (e.key === "m") return go_(() => bulkActions.move(ids).then(() => selecting() && clearSelection()));
  if (e.key === "d" && !selecting() && id && !chip) { e.preventDefault(); const t = state.tasks.find((x) => x.id === id); if (t) laterMenu(li, t); return true; }
  if (e.key === "d") return go_(() => bulkActions.reschedule(ids).then(clearSelection));
  if (["1", "2", "3", "4"].includes(e.key)) return go_(() => place("priority", e.key, null, ids));
  const these = () => ids.map((i) => state.tasks.find((x) => x.id === i)).filter((t) => t && t.status === "open");
  if (e.key === "+" || e.key === "=" || e.key === "-") return go_(() => stepPoints(these(), e.key === "-" ? -1 : 1));
  if (e.key === ">" || e.key === "<") return go_(() => nudgeDue(these(), e.key === ">" ? 1 : -1));
  if (e.key === "Delete" || e.key === "Backspace") return go_(() => bulkActions.delete(ids).then(clearSelection));
  if (e.altKey && (e.key === "ArrowUp" || e.key === "ArrowDown") && id) {
    const sib = siblings(li), drop = li.closest("[data-drop^='section:']");
    if (!drop) return false;
    const i = sib.indexOf(li) + (e.key === "ArrowUp" ? -1 : 1);
    if (i < 0 || i >= sib.length) return true;
    const [, a, b] = drop.dataset.drop.split(":");
    return go_(async () => { await place("section", a, b, [id], i); document.querySelector(`#task-${id} .body`)?.focus(); });
  }
  return false;
}

function moveSelection(step) {
  const rows = [...document.querySelectorAll("#view .task .body")];
  if (!rows.length) return;
  const i = rows.indexOf(document.activeElement);
  rows[Math.max(0, Math.min(rows.length - 1, i < 0 ? 0 : i + step))].focus();
}

// g then 1 / 2 / 3: focus a pane (its title shows the number). The sidebar's current link, the list's focused (or
// first) task, the open task's first control.
function focusPane(n) {
  if (n === 1) {
    const nav = $("#sideNav");
    if (nav.offsetParent) (nav.querySelector(".side-link.on") || nav.querySelector(".side-link"))?.focus();
  } else if (n === 2) {
    const rows = viewRows();
    (rows[Math.max(0, viewFocusAt)] || rows[0] || $("#view")).focus();
  } else if (n === 3 && detailOpen()) {
    $("#detail").querySelector("textarea, input, button:not(.close), [tabindex]")?.focus();
  }
}

function showKeys() {
  const rows = [["q or c", "Add a task"], ["/ or ⌘K", "Search and commands"], ["g then t / u / n / b / p / i / a", "Go to Today, Upcoming, Needs you, Browse, Points, Inbox, All tasks"], ["g then g", "The guide: a walk-through of Bounty"],
    ["g then 1 / 2 / 3", "Focus a pane: [1] the sidebar, [2] the list, [3] the open task"],
    ["j / k", "Move between tasks"], ["e or Enter", "Open the task"], ["x", "Select the task (shift-click: a range)"],
    ["m", "Move the task or the selection to a project (also on a board)"], ["d", "Reschedule the task or the selection (also on the calendar)"], ["1 – 4", "Set priority"], ["+ / −", "Points a step up or down"],
    ["> / <", "Due a day later or earlier"], ["Shift F10 or right-click", "The task's menu: dates, priority, points, move, give"], ["Alt ↑ / ↓", "Reorder in its section"],
    ["Delete", "Delete the task or the selection"], ["z", "Undo (the action in the last message)"],
    ["Esc", "Close, or clear the selection"], ["[", "Collapse the sidebar"], ["?", "This list"]];
  const single = h("input", { type: "checkbox", checked: prefs().singleKeys !== false });
  single.addEventListener("change", () => {
    setPref("singleKeys", single.checked);
    announce(single.checked ? "Single-key shortcuts on" : "Single-key shortcuts off");
  });
  const d = h("dialog", { class: "ask", "aria-label": "Keyboard shortcuts" }, h("form", { method: "dialog" }, h("h3", {}, "Keybindings"),
    h("dl", { class: "facts keys" }, rows.flatMap(([k, v]) => [h("dt", {}, h("kbd", {}, k)), h("dd", {}, v)])),
    h("p", { class: "small" }, "New here, or looking for something? ", h("a", { href: "#guide", onclick: () => d.close() }, "The guide"),
      " walks through all of Bounty."),
    h("label", { class: "keys-switch" }, single, h("span", {}, "Single-key shortcuts (letters, numbers, / and ?). Esc, Enter, Delete and ⌘K always work.")),
    h("div", { class: "row end" }, h("button", { class: "primary" }, h("span", { class: "kc always", "aria-hidden": "true" }, "[esc] "), "Done"))));
  d.addEventListener("close", () => d.remove());
  showModal(d);
}

// --- start --------------------------------------------------------------------------------------------

async function takeShared() {
  const q = new URLSearchParams(location.search);
  const text = ["title", "text", "url"].map((k) => (q.get(k) || "").trim()).filter(Boolean).join(" ");
  if (!text) return;
  history.replaceState(null, "", "/#today");
  await capture(text);
}

const lastMe = () => { try { return JSON.parse(localStorage.getItem("bountyMe") || "null"); } catch { return null; } };

function openApp() {
  $("#auth").hidden = true;
  $("#app").hidden = false;
  document.body.dataset.role = state.me.role;
}

function openRoute() {
  const p = parse(location.hash);
  go(p.name || "today", p.arg, { replace: true });
  if (p.open?.add) openQuickAdd();
  if (p.open?.task) openDetail({ taskId: p.open.task }).catch(() => {});
  if (p.open?.replan) openReplan(p.open.replan).catch(() => {});
}

let starting = Promise.resolve(), opened = false;
/** Open the app as whoever is logged in now: at the start, after logging in, and after switching accounts. */
function start() {
  starting = starting.catch(() => {}).then(begin);
  return starting;
}

async function begin() {
  // This device was here in the last day: show what it showed then, and ask the server meanwhile.
  const known = opened ? null : lastMe();
  opened = true;
  const early = Boolean(known && restore(known.user.id));
  if (early) {
    setAccount(known);
    openApp();
    openRoute();
    refresh(true).catch(() => {});
    checkComeback().catch(() => {});
  }
  try {
    const me = await api("GET", "/api/me", undefined, 15000);
    setAccount(me);
    localStorage.setItem("bountyMe", JSON.stringify(me));
  } catch (e) {
    // Can't reach the server (not logged out): carry on as the last known user so capture still works.
    if (!(e instanceof TypeError)) return;
    if (!early) {
      const me = lastMe();
      if (!me) return;
      setAccount(me);
    }
  }
  openApp();
  if (!early) {
    await checkComeback().catch(() => {}); // before anything else: opening the app counts as being back
    await refresh(true).catch(() => {});
    if (!state.me) return;
    openRoute();
  }
  startPolling();
  // Repeats and reminders follow each member's own timezone; save this device's the first time.
  api("GET", "/api/settings").then((s) => s.timezone || api("PATCH", "/api/settings", { timezone: Intl.DateTimeFormat().resolvedOptions().timeZone }))
    .catch(() => {});
  sync().catch(() => {});
  loadAi(); // AI buttons appear only once the server says a key is set
  takeShared().catch(() => {});
  loadRest();
}

watchForUpdates().catch(() => {});
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible" && state.me) { sync().catch(() => {}); refresh().catch(() => {}); }
});
start();
