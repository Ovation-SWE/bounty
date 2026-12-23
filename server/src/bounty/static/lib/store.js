// App state and the one refresh loop. GET /api/sync brings everything the first time and then only the tasks that
// changed. What this device just did shows at once, before the server has answered (`optimistic`), and is taken back
// if the server refuses. The last state is kept on the device, so the next start paints before the network.
//
// Listeners hear one of: "data" (redraw), "summary" (only the numbers in the chrome moved), "local" (something this
// device just did, not yet confirmed: redraw what comes from `state` alone).

import { get } from "./api.js";

export const state = {
  me: null,          // {id, name, role}: role is "admin" or "member"
  account: null,     // GET /api/me: {partner, partnerOf, isAdmin, hasPartner}
  summary: null,     // GET /api/summary
  tasks: [],         // open tasks, with what this device just did to them already applied
  facets: { projects: [], tags: [] },
  structure: { projects: [], sections: [], labels: [], filters: [] }, // GET /api/structure (filters: saved filters)
  rev: null,         // the summary's revision at the last refresh
  version: 0,        // moves whenever anything above does: the same version draws the same page
};

const listeners = new Set();
export const onChange = (fn) => { listeners.add(fn); return () => listeners.delete(fn); };
const emit = (what) => { for (const fn of listeners) fn(what); };

export const isAdmin = () => state.me?.role === "admin";
/** My accountability partner's name, or null. */
export const partnerName = () => state.account?.partner?.name || null;

let owner = null; // whose lists these are, also while nobody is logged in

/** Take in GET /api/me. Another member's lists never carry over. */
export function setAccount(me) {
  if (owner !== null && owner !== me.user.id) forget();
  owner = me.user.id;
  const account = { partner: null, partnerOf: [], isAdmin: me.user.role === "admin", ...me };
  if (!state.me || JSON.stringify(account) !== JSON.stringify(state.account)) state.version++;
  state.me = me.user;
  state.account = account;
  try { localStorage.removeItem("bountyViewing"); } catch { /* fine: from when reviewers could switch lists */ }
}

// --- what the server said, and what this device did since ------------------------------------------------------

const server = new Map(); // id -> the task as the server last sent it
let lines = { rev: null, items: null }; // see captures()
let overlays = [];        // {patches: Map(id -> fields, or null when it leaves the list), settled}
let token = null, tag = null, epoch = 0, chrome = "";

function forget() {
  epoch++;
  server.clear();
  overlays = [];
  token = tag = null;
  chrome = "";
  lines = { rev: null, items: null };
  Object.assign(state, { tasks: [], summary: null, rev: null, facets: { projects: [], tags: [] },
    structure: { projects: [], sections: [], labels: [], filters: [] } });
}

const RANK = { open: 0, done: 1 };
const text = (a, b) => (a < b ? -1 : a > b ? 1 : 0);
const listOrder = (a, b) => (RANK[a.status] ?? 2) - (RANK[b.status] ?? 2) || (!a.due) - (!b.due) || text(a.due || "", b.due || "") || b.id - a.id;

/** state.tasks from the server's tasks and the overlays. True if anything in it is different. */
function rebuild() {
  const now = Date.now();
  const late = (t) => t.status === "open" && Boolean(t.due) && Date.parse(t.due) < now;
  const out = [];
  for (let t of server.values()) {
    if (t.overdue !== late(t)) { t = { ...t, overdue: !t.overdue }; server.set(t.id, t); } // the clock moved, not the task
    for (const o of overlays) {
      if (!t || !o.patches.has(t.id)) continue;
      const p = o.patches.get(t.id);
      t = p && { ...t, ...p };
      if (t) t.overdue = late(t);
    }
    if (t) out.push(t);
  }
  out.sort(listOrder);
  const same = out.length === state.tasks.length && out.every((t, i) => t === state.tasks[i]);
  if (!same) { state.tasks = out; state.version++; }
  return !same;
}

/** Show a change before the server has it. `patches`: [[task id, its new fields, or null when it leaves the list]].
 *  Call settle() once the server took it (the next refresh then brings its own version), or undo() if it didn't. */
export function optimistic(patches) {
  const o = { patches: new Map(patches), settled: false };
  overlays.push(o);
  if (rebuild()) emit("local");
  return {
    settle() { o.settled = true; },
    undo() { overlays = overlays.filter((x) => x !== o); if (rebuild()) emit("local"); },
  };
}

/** `send()` a change to the server while the page already shows it. A refusal puts the page back and throws. */
export async function act(patches, send) {
  const o = optimistic(patches);
  try {
    const r = await send();
    o.settle();
    return r;
  } catch (e) {
    o.undo();
    throw e;
  }
}

const FIELDS = ["title", "notes", "due", "scheduledAt", "priority", "points", "durationMin", "dread", "effort",
  "firstStep", "cue", "projectId", "sectionId", "parentId"];
/** What editing `t` with a PATCH's `fields` will look like, as patches for optimistic(): the task, and its sub-tasks
 *  when it moves (they go along). The rules are tasks.py's (_place, update); whatever only the server can tell (a
 *  repeat rule, a default penalty) waits for its answer. */
export function shown(t, fields) {
  const out = {};
  for (const k of FIELDS) if (k in fields) out[k] = fields[k];
  if (typeof fields.tags === "string") out.tags = out.labels = fields.tags.split(/\s+/).filter(Boolean);
  const now = state.tasks.find((x) => x.id === t.id) || t;
  const parent = out.parentId ? state.tasks.find((x) => x.id === out.parentId) : null;
  if (parent) Object.assign(out, { projectId: parent.projectId, sectionId: parent.sectionId });
  if (!("projectId" in out) && !("sectionId" in out)) return [[t.id, out]];
  if (!("projectId" in out)) out.projectId = now.projectId;
  if (!("sectionId" in out)) out.sectionId = out.projectId === now.projectId ? now.sectionId : null;
  if (out.projectId === now.projectId && out.sectionId === now.sectionId) return [[t.id, out]];
  const place = { projectId: out.projectId, sectionId: out.sectionId, project: projectById(out.projectId)?.name || "" };
  Object.assign(out, place);
  if (!("parentId" in out)) out.parentId = null; // moved elsewhere: out from under its parent
  const under = new Set([t.id]);
  for (let n = -1; n !== under.size;) {
    n = under.size;
    for (const x of state.tasks) if (under.has(x.parentId)) under.add(x.id);
  }
  under.delete(t.id);
  return [[t.id, out], ...[...under].map((id) => [id, place])];
}

// --- the refresh loop ------------------------------------------------------------------------------------------

let running = null, queued = null;
/** Fetch what changed. Concurrent calls share one fetch; `force` (after a write) wants one that starts after now,
 *  and has the views redraw even if nothing moved. */
export function refresh(force = false) {
  if (!running) return start(force);
  if (!force) return running;
  queued ||= running.catch(() => {}).then(() => { queued = null; return running ? refresh(true) : start(true); });
  return queued;
}
function start(force) {
  const p = pull(force).finally(() => { if (running === p) running = null; });
  running = p;
  return p;
}

let onOther = () => {};
/** Called when the server answers for another member (switched in another tab). */
export const setOtherAccountHandler = (fn) => { onOther = fn; };

async function pull(force) {
  const mine = epoch, settled = overlays.filter((o) => o.settled);
  const r = await get("/api/sync", { since: token, structure: tag }, 20000);
  if (mine !== epoch) return;
  if (state.me && r.user !== state.me.id) { forget(); onOther(); return; }
  if (r.reset) server.clear();
  for (const t of r.tasks) server.set(t.id, t);
  for (const id of r.gone) server.delete(id);
  overlays = overlays.filter((o) => !settled.includes(o));
  token = r.token;
  let moved = rebuild();
  if (r.structure) {
    state.structure = { filters: [], ...r.structure };
    state.facets = r.facets;
    tag = r.structureTag;
    state.version++;
    moved = true;
  }
  const s = r.summary;
  const now = JSON.stringify({ ...s, rev: 0, wallet: { ...s.wallet, asOf: 0 } });
  const numbers = now !== chrome;
  if (numbers) { chrome = now; state.version++; }
  const other = s.rev !== state.rev; // someone wrote something: a view that asks the server itself may have news
  state.summary = s;
  state.rev = s.rev;
  if (moved || numbers) keepSoon();
  seen();
  if (force || moved || other) emit("data"); else if (numbers) emit("summary");
}

/** After this device writes: refresh now, and tell views to redraw even if the lists didn't move. */
export async function changed() {
  await refresh(true);
}

// A stream says when anything changed (never what), so another device's change shows within a second; polling covers
// for it when it can't connect. Only while the page is on screen.
let timer = null, stream = null, soon = null, every = 20000;
const visible = () => document.visibilityState === "visible";
const poke = () => { clearTimeout(soon); soon = setTimeout(() => { if (visible() && state.me) refresh().catch(() => {}); }, 300); };

function listen(on) {
  if (!on || !window.EventSource) { stream?.close(); stream = null; return; }
  if (stream && stream.readyState !== EventSource.CLOSED) return;
  stream = new EventSource("/api/events");
  stream.onmessage = (e) => { if (e.data !== String(state.summary?.rev)) poke(); };
}

export function startPolling(ms = 20000) {
  every = ms;
  clearInterval(timer);
  timer = setInterval(() => {
    if (!visible() || !state.me) return;
    if (stream?.readyState === EventSource.CLOSED) listen(true); // it doesn't come back by itself after an error page
    refresh().catch(() => {});
  }, every);
  listen(visible());
}
export function stopPolling() {
  clearInterval(timer);
  clearTimeout(soon);
  listen(false);
}
document.addEventListener("visibilitychange", () => { if (timer && state.me) listen(visible()); });

// --- the last state, kept on this device -------------------------------------------------------------------------

const KEPT = "bountyState", SEEN = "bountySeen", MAX_KEPT = 2_000_000, FRESH = 86400000;
let keeping = null;
const seen = () => { try { localStorage.setItem(SEEN, String(Date.now())); } catch { /* fine */ } };

function keepSoon() {
  if (keeping) return;
  keeping = setTimeout(() => {
    keeping = null;
    if (!state.me || !token) return;
    try {
      const s = JSON.stringify({ v: 1, user: state.me.id, token, tag, tasks: [...server.values()],
        structure: state.structure, facets: state.facets, summary: state.summary });
      if (s.length <= MAX_KEPT) localStorage.setItem(KEPT, s); else localStorage.removeItem(KEPT);
    } catch { try { localStorage.removeItem(KEPT); } catch { /* fine */ } }
  }, 1500);
}

/** Take up where `userId` left off on this device, if that was in the last day. True if there was something. */
export function restore(userId) {
  try {
    if (Date.now() - Number(localStorage.getItem(SEEN) || 0) > FRESH) return false;
    const k = JSON.parse(localStorage.getItem(KEPT) || "null");
    if (k?.v !== 1 || k.user !== userId) return false;
    forget();
    owner = userId;
    for (const t of k.tasks) server.set(t.id, t);
    Object.assign(state, { structure: k.structure, facets: k.facets, summary: k.summary, rev: k.summary.rev });
    token = k.token;
    tag = k.tag;
    rebuild();
    state.version++;
    return true;
  } catch { forget(); return false; }
}

/** Logged out: nothing of this member stays, here or on the device. */
export function clearState() {
  clearTimeout(keeping);
  keeping = null;
  stopPolling();
  forget();
  try { localStorage.removeItem(KEPT); localStorage.removeItem(SEEN); } catch { /* fine */ }
}

/** The captured lines without points. Fetched once per revision, so a redraw doesn't ask again. */
export function captures() {
  if (lines.rev !== state.rev || !lines.items) {
    const mine = { rev: state.rev, items: get("/api/capture") };
    lines = mine;
    mine.items.catch(() => { if (lines === mine) lines = { rev: null, items: null }; });
  }
  return lines.items;
}

// --- derived lists ----------------------------------------------------------------------------------

export const openTasks = () => state.tasks.filter((t) => t.status === "open");
export const byDue = (a, b) => text(a.due || "￿", b.due || "￿") || a.id - b.id;
/** How many open tasks each project has: Map(projectId, or null for none -> n). Counted once per version. */
let perProject = { version: -1, counts: null };
export function projectCounts() {
  if (perProject.version !== state.version) {
    const counts = new Map();
    for (const t of state.tasks) if (t.status === "open") counts.set(t.projectId ?? null, (counts.get(t.projectId ?? null) || 0) + 1);
    perProject = { version: state.version, counts };
  }
  return perProject.counts;
}

// --- projects, sections, labels ---------------------------------------------------------------------

export const projectById = (id) => state.structure.projects.find((p) => p.id === id) || null;
/** A project by its route argument: a name (your own first), or "id:<n>" (how a project shared with you is linked,
 *  since its name may clash with one of yours). */
export const projectByName = (name) => {
  const byId = /^id:(\d+)$/.exec(String(name));
  if (byId) return projectById(Number(byId[1]));
  const ps = [...state.structure.projects].sort((a, b) => (b.mine !== false) - (a.mine !== false));
  return ps.find((p) => p.name === name) || ps.find((p) => p.name.toLowerCase() === String(name).toLowerCase()) || null;
};
/** The route argument for a project: its name, or "id:<n>" for one someone shared with you. */
export const projectArg = (p) => (p.mine === false ? `id:${p.id}` : p.name);
export const sectionsOf = (projectId) => state.structure.sections.filter((s) => s.projectId === projectId)
  .sort((a, b) => a.position - b.position || a.id - b.id);
export const byPosition = (a, b) => a.position - b.position || a.id - b.id;
/** Projects as a tree, favorites first: [{project, depth}] in display order. */
export function projectTree({ archived = false } = {}) {
  const ps = state.structure.projects.filter((p) => archived || !p.archived);
  const ids = new Set(ps.map((p) => p.id));
  const out = [];
  const walk = (parent, depth) => ps.filter((p) => (ids.has(p.parentId) ? p.parentId : null) === parent)
    .sort((a, b) => (b.favorite - a.favorite) || byPosition(a, b))
    .forEach((p) => { out.push({ project: p, depth }); walk(p.id, depth + 1); });
  walk(null, 0);
  return out;
}
