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
      const [tasks, facets] = await Promise.all([get("/api/tasks", { status: "active", limit: 1000 }), get("/api/facets")]);
      state.tasks = tasks;
      state.facets = facets;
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
