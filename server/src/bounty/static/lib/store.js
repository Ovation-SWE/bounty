// App state and the one refresh loop. The server's summary carries a revision that moves on any write;
// the open-task list and facets are refetched only when it moved. Views re-render on "change".

import { get } from "./api.js";

export const state = {
  me: null,          // {id, name, role}
  hasPartner: false,
  summary: null,     // GET /api/summary
  tasks: [],         // open and awaiting-review tasks (status=active)
  facets: { projects: [], tags: [] },
  rev: null,
};

const listeners = new Set();
export const onChange = (fn) => { listeners.add(fn); return () => listeners.delete(fn); };
const emit = (what) => { for (const fn of listeners) fn(what); };

export const isOwner = () => state.me?.role === "owner";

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
