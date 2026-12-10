// App state and the one refresh loop. The server's summary carries a revision that moves on any write;
// the open-task list and facets are refetched only when it moved. Views re-render on "change".

import { get, setMember } from "./api.js";

export const state = {
  me: null,          // {id, name, role}: role is "admin" or "member"
  account: null,     // GET /api/me: {reviewer, reviewees, isAdmin, hasPartner}
  viewing: null,     // whose lists are showing: your own id, or a member you review
  hasPartner: false, // does the member whose lists these are have a reviewer?
  summary: null,     // GET /api/summary
  tasks: [],         // open and awaiting-review tasks (status=active)
  facets: { projects: [], tags: [] },
  structure: { projects: [], sections: [], labels: [], filters: [] }, // GET /api/structure (filters: saved filters)
  pending: new Map(), // task id -> its change request waiting for the reviewer
  rev: null,
};

const listeners = new Set();
export const onChange = (fn) => { listeners.add(fn); return () => listeners.delete(fn); };
const emit = (what) => { for (const fn of listeners) fn(what); };

/** Are these lists mine (not a member I'm reviewing)? */
export const isMine = () => !state.viewing || state.viewing === state.me?.id;
/** The member whose lists I'm looking at as their reviewer, or null. */
export const reviewing = () => (isMine() ? null : state.account?.reviewees.find((m) => m.id === state.viewing) || null);
/** Do I review this member? */
export const reviews = (userId) => Boolean(state.account?.reviewees.some((m) => m.id === userId));
export const isAdmin = () => state.me?.role === "admin";

/** Take in GET /api/me and go back to the member I was viewing, if I still review them. */
export function setAccount(me) {
  state.me = me.user;
  state.account = { reviewer: null, reviewees: [], isAdmin: me.user.role === "admin", ...me };
  let v = null;
  try { v = Number(localStorage.getItem("bountyViewing")) || null; } catch { /* fine */ }
  view(reviews(v) ? v : me.user.id);
}

/** Show my own lists, or those of a member I review. */
export function view(id) {
  state.viewing = id;
  setMember(id === state.me.id ? null : id);
  state.hasPartner = id === state.me.id ? Boolean(state.account.hasPartner) : true;
  try { localStorage.setItem("bountyViewing", id === state.me.id ? "" : String(id)); } catch { /* fine */ }
}

let inflight = null, lastData = 0;
const STALE = 5 * 60000; // "overdue" moves with the clock, not with writes: refetch now and then anyway
/** Fetch the summary; refetch lists if anything changed (or `force`). Concurrent calls share one fetch. */
export function refresh(force = false) {
  if (inflight && !force) return inflight;
  const p = (async () => {
    const s = await get("/api/summary");
    state.summary = s;
    emit("summary");
    if (force || s.rev !== state.rev || Date.now() - lastData > STALE) {
      const [tasks, facets, structure, pending] = await Promise.all([get("/api/tasks", { status: "active", limit: 1000 }),
        get("/api/facets"), get("/api/structure").catch(() => state.structure), get("/api/changes").catch(() => [])]);
      state.tasks = tasks;
      state.facets = facets;
      state.structure = { filters: [], ...structure };
      state.pending = new Map(pending.filter((c) => c.taskId && c.status === "pending").map((c) => [c.taskId, c]));
      state.rev = s.rev;
      lastData = Date.now();
      emit("data");
    }
  })().finally(() => { if (inflight === p) inflight = null; });
  inflight = p;
  return p;
}

/** After this device writes: refresh now, and tell views to redraw even if the lists didn't move. */
export async function changed() {
  await refresh(true);
}

let timer = null;
export function startPolling(ms = 20000) {
  clearInterval(timer);
  timer = setInterval(() => { if (document.visibilityState === "visible") refresh().catch(() => {}); }, ms);
}

// --- derived lists ----------------------------------------------------------------------------------

export const openTasks = () => state.tasks.filter((t) => t.status === "open");
export const byDue = (a, b) => (a.due || "￿").localeCompare(b.due || "￿") || a.id - b.id;

// --- projects, sections, labels ---------------------------------------------------------------------

export const projectById = (id) => state.structure.projects.find((p) => p.id === id) || null;
export const projectByName = (name) => state.structure.projects.find((p) => p.name === name)
  || state.structure.projects.find((p) => p.name.toLowerCase() === String(name).toLowerCase()) || null;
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
