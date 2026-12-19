// App state and the one refresh loop. The server's summary carries a revision that moves on any write;
// the open-task list and facets are refetched only when it moved. Views re-render on "change".

import { get } from "./api.js";

export const state = {
  me: null,          // {id, name, role}: role is "admin" or "member"
  account: null,     // GET /api/me: {partner, partnerOf, isAdmin, hasPartner}
  summary: null,     // GET /api/summary
  tasks: [],         // open tasks (status=active)
  facets: { projects: [], tags: [] },
  structure: { projects: [], sections: [], labels: [], filters: [] }, // GET /api/structure (filters: saved filters)
  rev: null,
};

const listeners = new Set();
export const onChange = (fn) => { listeners.add(fn); return () => listeners.delete(fn); };
const emit = (what) => { for (const fn of listeners) fn(what); };

export const isAdmin = () => state.me?.role === "admin";
/** My accountability partner's name, or null. */
export const partnerName = () => state.account?.partner?.name || null;

/** Take in GET /api/me. */
export function setAccount(me) {
  state.me = me.user;
  state.account = { partner: null, partnerOf: [], isAdmin: me.user.role === "admin", ...me };
  try { localStorage.removeItem("bountyViewing"); } catch { /* fine: from when reviewers could switch lists */ }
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
      const [tasks, facets, structure] = await Promise.all([get("/api/tasks", { status: "active", limit: 1000 }),
        get("/api/facets"), get("/api/structure").catch(() => state.structure)]);
      state.tasks = tasks;
      state.facets = facets;
      state.structure = { filters: [], ...structure };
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
