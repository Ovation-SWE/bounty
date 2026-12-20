// Who you can give a task to: the members who added you as a contact (or chose you as their partner), from
// /api/members (`canOffer`), minus blocks. Fetched once and kept for a minute, so the quick add's "For" chips and
// the drag dock's "Give to" row can draw at once. A task in a project you share can also go to its members; the
// server says so (give.py) when you try.

import { get, post } from "./api.js";
import { state } from "./store.js";
import { toast } from "./ui.js";

let cache = null, at = 0, pending = null;
const TTL = 60000;

/** [{id, name}] you can give tasks to, by name. Never throws: offline, the last list (or none). */
export async function givable() {
  if (cache && Date.now() - at < TTL) return cache;
  pending ??= get("/api/members").then((ms) => {
    cache = ms.filter((m) => m.id !== state.me?.id && m.canOffer && !m.isBlocked)
      .map((m) => ({ id: m.id, name: m.name }))
      .sort((a, b) => a.name.localeCompare(b.name));
    at = Date.now();
    return cache;
  }).catch(() => cache || []).finally(() => { pending = null; });
  return pending;
}

/** What givable() last found, without waiting (for drawing during a drag). */
export const givableNow = () => cache || [];

/** A fresh key for a retryable give. */
export const newKey = () => (crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`);

/** Give one of your tasks (`to`: a member's id or "anyone"). Says what happened; throws what went wrong. */
export async function giveTask(task, to, { penalty = null, quiet = false } = {}) {
  const body = { to, idem_key: newKey() };
  if (penalty != null) body.penalty = penalty;
  const r = await post(`/api/tasks/${task.id}/give`, body);
  if (!quiet) toast(r.post ? `Up for grabs: ${task.title}` : `Offered to ${r.task?.given?.to || "them"}: ${task.title}`);
  return r;
}

/** Can this task be given now? (open, not repeating, not already offered or posted) */
export const canGive = (t) => t && t.status === "open" && !t.repeat && !t.given;
