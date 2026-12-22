// Task actions shared by rows, the detail pane, gestures and shortcuts.

import { del, patch, post } from "./api.js";
import { changed, state } from "./store.js";
import { addDays, ask, fmtPts, startOfDay, toast, toastText } from "./ui.js";
import { POINT_STEPS } from "../components/pickers.js";

export async function complete(t) {
  const r = await post(`/api/tasks/${t.id}/done`);
  toast(`+${fmtPts(t.points)} points`, { label: "Undo", run: () => undo(t, true).catch((e) => toast(e.message)) });
  await changed();
  return r;
}

export async function undo(t, quiet = false) {
  await post(`/api/tasks/${t.id}/undo`);
  if (!quiet) toast(`Undone: −${fmtPts(t.points)} points`);
  await changed();
}

/** Save some fields. */
export async function save(t, fields, { quiet = false } = {}) {
  const r = await patch(`/api/tasks/${t.id}`, fields);
  if (!quiet) toast("Saved");
  await changed();
  return r;
}

export async function remove(t) {
  if (!(await ask({ title: `Delete “${t.title}”?`, ok: "Delete", danger: true }))) return false;
  const r = await del(`/api/tasks/${t.id}`);
  toast("Deleted");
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
  return undoable(tasks, () => moveTo(tasks, day));
}
async function moveTo(tasks, day) {
  for (const t of tasks) {
    let due = movedDue(t, day);
    if (due < new Date()) due = new Date(Date.now() + 3600000); // never "move" something into the past
    await patch(`/api/tasks/${t.id}`, { due: due.toISOString() });
  }
  toast(tasks.length === 1 ? "Moved" : `${tasks.length} tasks moved`);
  await changed();
}

/** Points one step up (1) or down (-1) the scale (1, 2, 3, 5, 8 …), for each task. With Undo. */
export async function stepPoints(tasks, dir) {
  const next = (p) => (dir > 0 ? POINT_STEPS.find((s) => s > p) ?? POINT_STEPS.at(-1) : [...POINT_STEPS].reverse().find((s) => s < p) ?? POINT_STEPS[0]);
  return undoable(tasks, async () => {
    for (const t of tasks) await patch(`/api/tasks/${t.id}`, { points: next(t.points || 0) });
    toast(tasks.length === 1 ? `${fmtPts(next(tasks[0].points || 0))} points` : `${tasks.length} tasks changed`);
    await changed();
  });
}

/** The due date `days` later (or earlier), same time; a task without one gets tomorrow at 6pm. With Undo. */
export async function nudgeDue(tasks, days) {
  return undoable(tasks, async () => {
    for (const t of tasks) {
      let due = t.due ? addDays(new Date(t.due), days) : movedDue(t, addDays(new Date(), 1));
      if (due < new Date()) due = new Date(Date.now() + 3600000);
      await patch(`/api/tasks/${t.id}`, { due: due.toISOString() });
    }
    const d = tasks.length === 1 ? new Date(tasks[0].due ? addDays(new Date(tasks[0].due), days) : addDays(new Date(), 1)) : null;
    toast(d ? `Due ${d.toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" })}` : `${tasks.length} tasks moved`);
    await changed();
  });
}

// --- undo for edits: dates, priority, points, where a task sits ------------------------------------------------

const UNDO_FIELDS = ["due", "scheduledAt", "priority", "points", "projectId", "sectionId", "parentId"];
const snap = (t) => Object.fromEntries(UNDO_FIELDS.map((k) => [k, t[k] ?? null]));
const same = (k, a, b) => (k === "due" || k === "scheduledAt" ? (a ? Date.parse(a) : null) === (b ? Date.parse(b) : null) : a === b);

/** Remember `tasks` as they are, run `fn` (which says what it did in a toast), then offer Undo in that toast: it
 *  puts back whatever changed. A due time moved straight back doesn't count as postponed (the server sees to it). */
export async function undoable(tasks, fn, msg = null) {
  const before = tasks.filter((t) => t?.id).map((t) => ({ id: t.id, title: t.title, fields: snap(t) }));
  const r = await fn();
  if (!before.length) return r;
  const text = msg || toastText() || (before.length === 1 ? "Changed" : `${before.length} tasks changed`);
  toast(text, { label: "Undo", run: () => putBack(before).catch((e) => toast(e.message)) });
  return r;
}

async function putBack(before) {
  let n = 0;
  for (const b of before) {
    const now = state.tasks.find((t) => t.id === b.id);
    if (!now || now.status !== "open") continue;
    const fields = Object.fromEntries(Object.entries(b.fields).filter(([k, v]) => !same(k, v, now[k] ?? null)));
    if (!Object.keys(fields).length) continue;
    await patch(`/api/tasks/${b.id}`, fields);
    n++;
  }
  toast(n ? (before.length === 1 ? "Put back" : `${n} put back`) : "Nothing to put back");
  await changed();
}

// Only the member whose task it is checks it off or undoes it (a check-off can be undone any time).
export const canCheck = (t) => t.userId === state.me?.id && t.status === "open";
export const canUndo = (t) => t.userId === state.me?.id && (t.status === "done" || t.status === "approved");
