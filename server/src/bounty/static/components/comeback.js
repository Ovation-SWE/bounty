// Welcome back: after a few days away, the first thing the app shows is not a list but one small step and a
// fresh start for what went overdue. "Not now" closes it. Opening the app counts as being back (POST /api/active),
// so it shows once per absence.

import { get, post } from "../lib/api.js";
import { changed, isMine, state } from "../lib/store.js";
import { h, showModal, toast } from "../lib/ui.js";
import { startWork } from "./work.js";

/** Read GET /api/comeback, then say "I'm here". Shows the sheet first when it's due. */
export async function checkComeback() {
  if (!isMine()) return;
  let r = null;
  try { r = await get("/api/comeback", { member: null }); } catch { /* offline: no sheet */ }
  post("/api/active").catch(() => {});
  if (r?.show) await showComeback(r);
}

export function movedText(m) {
  const bits = [`${m.moved} moved`];
  if (m.waiting) bits.push(`${m.waiting} waiting for ${state.account.reviewer?.name || "your reviewer"}`);
  if (m.failed) bits.push(`${m.failed} couldn't move`);
  return bits.join(", ") + ".";
}

function showComeback(r) {
  const tip = r.suggestion;
  const status = h("p", { class: "muted", role: "status" });
  const body = h("div", {},
    tip ? h("p", { class: "comeback-step" }, tip.text) : null,
    tip ? h("p", { class: "muted small" }, tip.task.title) : null);
  const start = tip && tip.kind === "step" ? h("button", { type: "button", class: "primary", onclick: async () => {
    try { await startWork(tip.task, 5); dlg.close("ok"); } catch (e) { toast(e.message); }
  } }, "Start 5 minutes") : null;
  const fresh = r.freshStart.count ? h("button", { type: "button", class: "ghost", onclick: async () => {
    fresh.disabled = true;
    try {
      const m = await post("/api/comeback/fresh-start", { idem_key: `fresh-${r.lastActive}` });
      status.textContent = `Fresh start: ${movedText(m)}`;
      fresh.remove();
      await changed();
    } catch (e) { status.textContent = e.message; fresh.disabled = false; }
  } }, `Fresh start: move ${r.freshStart.count} overdue to ${r.freshStart.label.toLowerCase()}`) : null;
  const dlg = h("dialog", { class: "ask comeback", "aria-label": "Welcome back" }, h("form", { method: "dialog" },
    h("h3", {}, "Welcome back."),
    h("p", { class: "muted" }, "Nothing is on fire. One small thing to start with:"),
    body, status,
    h("div", { class: "row wrap" }, start, fresh),
    h("div", { class: "row end" }, h("button", { value: "cancel", class: "ghost" }, "Not now"))));
  return new Promise((resolve) => {
    dlg.addEventListener("close", () => { dlg.remove(); resolve(); });
    showModal(dlg);
    (start || fresh || dlg.querySelector("button[value=cancel]")).focus();
  });
}
