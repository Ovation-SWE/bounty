// Captured lines go to a queue in localStorage first, so a dropped connection never loses one.
// The server reads the line (quick.py), so the web app, the CLI and Android always agree.

import { createQueue, flush } from "/capture-queue.js";
import { changed, state } from "./store.js";
import { fmtPts, toast } from "./ui.js";

const queue = createQueue(localStorage);
let onLogin = () => {};
export const setNeedsLogin = (fn) => { onLogin = fn; };
const queuedListeners = new Set();
export const onQueued = (fn) => queuedListeners.add(fn);
export const queued = () => queue.size();
const announce = () => { for (const fn of queuedListeners) fn(queue.size()); };

/** Send what's queued. Safe any time: the server counts a retried idem_key once. */
export async function sync() {
  if (!queue.size()) return;
  const r = await flush(queue, async (item) => {
    const res = await fetch("/api/capture", {
      method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: item.text, idem_key: item.key, at: item.at }),
    });
    return { status: res.status, data: await res.json().catch(() => null) };
  });
  announce();
  for (const { item, error } of r.dropped) toast(`Couldn't add “${item.text}”: ${error}`);
  const made = r.sent.filter((s) => s.data?.task);
  const filed = r.sent.length - made.length;
  if (made.length === 1 && !filed) toast(`Added: ${made[0].data.task.title} · ${fmtPts(made[0].data.task.points)} pts`);
  else if (made.length && !filed) toast(`Added ${made.length} tasks`);
  else if (filed && !made.length) toast(filed === 1 ? "In your inbox: set its points when you're ready" : `${filed} lines in your inbox`);
  else if (r.sent.length) toast(`Added ${made.length}, ${filed} to your inbox`);
  if (r.sent.length && state.me) await changed();
  if (r.needsLogin) onLogin();
}

export function capture(text) {
  queue.push(text);
  announce();
  return sync().then(() => {
    if (queue.size()) toast("Saved. It will sync when Bounty is reachable.");
  });
}

/** Capture several lines in order, then send them together (one toast). */
export function captureMany(texts) {
  for (const t of texts) queue.push(t);
  announce();
  return sync().then(() => {
    if (queue.size()) toast("Saved. They will sync when Bounty is reachable.");
  });
}

setInterval(() => { if (queue.size()) sync().catch(() => {}); }, 30000);
window.addEventListener("online", () => sync().catch(() => {}));
