// Task actions shared by rows, the detail pane, gestures and shortcuts.

import { del, patch, post } from "./api.js";
import { changed, state } from "./store.js";
import { addDays, ask, fmtPts, startOfDay, toast } from "./ui.js";

export async function complete(t) {
  const r = await post(`/api/tasks/${t.id}/done`);
  toast(`+${fmtPts(t.points)} points` + (r.task.status === "done" ? ", pending your reviewer's review" : ""),
    { label: "Undo", run: () => undo(t, true).catch((e) => toast(e.message)) });
  await changed();
  return r;
}

export async function undo(t, quiet = false) {
  await post(`/api/tasks/${t.id}/undo`);
  if (!quiet) toast(`Undone: −${fmtPts(t.points)} points`);
  await changed();
}

/** Save some fields. Anything that eases a penalty goes to the reviewer as a change request instead. */
export async function save(t, fields, { quiet = false } = {}) {
  const r = await patch(`/api/tasks/${t.id}`, fields);
  if (r.change) toast(`Sent to your reviewer: ${r.change.summary}`);
  else if (!quiet) toast("Saved");
  await changed();
  return r;
}

export async function remove(t) {
  if (!(await ask({ title: `Delete “${t.title}”?`, ok: "Delete", danger: true }))) return false;
  const r = await del(`/api/tasks/${t.id}`);
  toast(r.deleted ? "Deleted" : "Sent to your reviewer. The task stays until they approve.");
  await changed();
  return true;
}

/** Due time for "move to <day>": the same clock time on that day, or 6pm for a task that had none. */
export function movedDue(t, day) {
  const old = t.due ? new Date(t.due) : null;
  const d = startOfDay(day);
  d.setHours(old ? old.getHours() : 18, old ? old.getMinutes() : 0);
  return d;
}

export const RESCHEDULE = [
  ["Today", () => new Date()],
  ["Tomorrow", () => addDays(new Date(), 1)],
  ["Next week", () => { const d = new Date(); return addDays(d, ((8 - d.getDay()) % 7) || 7); }],
];

export async function reschedule(tasks, day) {
  let requests = 0;
  for (const t of tasks) {
    let due = movedDue(t, day);
    if (due < new Date()) due = new Date(Date.now() + 3600000); // never "move" something into the past
    const r = await patch(`/api/tasks/${t.id}`, { due: due.toISOString() });
    if (r.change) requests++;
  }
  toast(requests ? `${tasks.length - requests} moved, ${requests} sent to your reviewer to approve`
    : tasks.length === 1 ? "Moved" : `${tasks.length} tasks moved`);
  await changed();
}

// Only the member whose task it is checks it off or undoes it; their reviewer reviews it.
export const canCheck = (t) => t.userId === state.me?.id && t.status === "open";
export const canUndo = (t) => t.userId === state.me?.id && (t.status === "done" || (t.status === "approved" && !state.account?.hasPartner));
