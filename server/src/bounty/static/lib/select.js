// Multi-select and the bulk bar. Long-press a row on a phone; shift-, cmd- or ctrl-click on a desktop, or `x` on
// the focused row. While anything is selected a plain tap toggles rows instead of opening them; Esc clears.
// Every bulk action is one POST /api/tasks/bulk: the server applies each task through its normal path and edits
// that ease a penalty wait for the reviewer (the result says which).

import { post } from "./api.js";
import { changed, projectTree, sectionsOf, state } from "./store.js";
import { addDays, announce, ask, dayKey, fill, h, icon, run, showModal, toast } from "./ui.js";

const sel = new Set();
let last = null;

export const isSelected = (id) => sel.has(id);
export const selecting = () => sel.size > 0;
export const selectedIds = () => [...sel];

export function toggle(id, on = !sel.has(id)) {
  if (on) sel.add(id); else sel.delete(id);
  last = id;
  sync();
}

export function clearSelection() {
  if (!sel.size) return;
  sel.clear();
  sync();
}

const rows = () => [...document.querySelectorAll("#view .task[data-id]")];

/** Mark the rows on screen and show (or hide) the bar. Views call nothing: rows read isSelected() as they draw. */
export function sync() {
  for (const li of rows()) {
    const on = sel.has(Number(li.dataset.id));
    li.classList.toggle("selected", on);
    // Screen readers hear "selected" as part of the row's button (a list item can't carry aria-selected).
    const body = li.querySelector(":scope > .body");
    const note = body?.querySelector(":scope > .sel-note");
    if (on && body && !note) body.append(h("span", { class: "sr-only sel-note" }, ", selected"));
    else if (!on) note?.remove();
  }
  document.body.classList.toggle("selecting", sel.size > 0);
  if (sel.size !== said) { said = sel.size; announce(sel.size ? `${sel.size} selected` : "Selection cleared"); }
  drawBar();
}
let said = 0;

function range(to) {
  const ids = rows().map((li) => Number(li.dataset.id));
  const a = ids.indexOf(last), b = ids.indexOf(to);
  if (a < 0 || b < 0) return toggle(to);
  for (const id of ids.slice(Math.min(a, b), Math.max(a, b) + 1)) sel.add(id);
  last = to;
  sync();
}

/** A one-use key, so a retried request counts once. */
const key = (what) => `${what}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;

/** Run one bulk action and say what happened. Returns the server's answer. */
export async function bulk(action, ids, extra = {}) {
  const r = await post("/api/tasks/bulk", { action, ids, idem_key: key(action), ...extra });
  const failed = r.results.filter((x) => !x.ok);
  const bits = [`${r.ok - r.changes} of ${r.results.length} ${verb[action] || "changed"}`];
  if (r.changes) bits.push(`${r.changes} sent to your reviewer`);
  if (failed.length) bits.push(`${failed.length} failed: ${failed[0].error}`);
  toast(r.results.length === 1 && !failed.length && !r.changes ? cap(verb[action] || "Done") : bits.join(", "));
  await changed();
  return r;
}
const verb = { complete: "finished", reschedule: "moved", move: "moved", priority: "changed", label: "labelled",
  unlabel: "changed", delete: "deleted" };
const cap = (s) => s[0].toUpperCase() + s.slice(1);

// --- pickers -------------------------------------------------------------------------------------------

/** Pick one of `items` ({label, value, depth?, ico?}) in a dialog. Resolves to the value, or undefined. */
export function pick(title, items) {
  return new Promise((resolve) => {
    let value;
    const dlg = h("dialog", { class: "ask pick", "aria-label": title },
      h("form", { method: "dialog" }, h("h3", {}, title),
        h("ul", { class: "pick-list" }, items.map((it) => h("li", {},
          h("button", { type: "button", class: "ghost", style: it.depth ? `padding-left: ${0.9 + it.depth}rem` : null,
            onclick: () => { value = it.value; dlg.close(); } }, it.ico ? icon(it.ico, "ico sm") : null, it.label)))),
        h("div", { class: "row end" }, h("button", { value: "cancel", class: "ghost" }, "Cancel"))));
    dlg.addEventListener("close", () => { dlg.remove(); resolve(value); });
    showModal(dlg);
    dlg.querySelector(".pick-list button")?.focus();
  });
}

/** Where to: a project (or none) and maybe one of its sections. Resolves to {projectId, sectionId} or undefined. */
export function pickPlace() {
  const items = [{ label: "No project", value: { projectId: null, sectionId: null }, ico: "inbox" }];
  for (const { project: p, depth } of projectTree()) {
    items.push({ label: p.name, value: { projectId: p.id, sectionId: null }, depth, ico: "folder" });
    for (const s of sectionsOf(p.id)) items.push({ label: `/ ${s.name}`, value: { projectId: p.id, sectionId: s.id }, depth: depth + 1.5 });
  }
  return pick("Move to", items);
}

export const PRIORITIES = [[1, "P1 · urgent"], [2, "P2 · high"], [3, "P3 · medium"], [4, "P4 · none"]];

export function pickDay() {
  const d = new Date();
  const items = [["Today", d], ["Tomorrow", addDays(d, 1)], ["Next week", addDays(d, ((8 - d.getDay()) % 7) || 7)],
    ["In two weeks", addDays(d, 14)]].map(([label, x]) => ({ label, value: dayKey(x) }));
  items.push({ label: "Pick a date…", value: "pick" });
  items.push({ label: "No date", value: null });
  return pick("Reschedule to", items).then(async (v) => {
    if (v !== "pick") return v;
    const typed = await ask({ title: "Reschedule to", body: "A date, as YYYY-MM-DD.", input: "YYYY-MM-DD", value: dayKey(d), ok: "Move" });
    if (!typed) return undefined;
    if (!/^\d{4}-\d{2}-\d{2}$/.test(typed.trim())) { toast("Use YYYY-MM-DD"); return undefined; }
    return typed.trim();
  });
}

// --- the actions, for the bar and the keyboard -------------------------------------------------------------

export const actions = {
  complete: (ids) => bulk("complete", ids),
  async reschedule(ids) {
    const day = await pickDay();
    if (day === undefined) return;
    await bulk("reschedule", ids, day === null ? { due: null } : { date: day });
  },
  async move(ids) {
    const to = await pickPlace();
    if (to) await bulk("move", ids, to);
  },
  async priority(ids) {
    const p = await pick("Priority", PRIORITIES.map(([n, label]) => ({ label, value: n })));
    if (p) await bulk("priority", ids, { priority: p });
  },
  async label(ids) {
    const names = state.structure.labels.map((l) => l.name);
    const items = names.map((n) => ({ label: `#${n}`, value: n, ico: "hash" }));
    items.push({ label: "New label…", value: "" });
    let name = await pick("Add a label", items);
    if (name === "") name = await ask({ title: "New label", input: "Name, no spaces", ok: "Add" });
    if (name && name.trim()) await bulk("label", ids, { label: name.trim() });
  },
  async delete(ids) {
    if (await ask({ title: `Delete ${ids.length} task${ids.length === 1 ? "" : "s"}?`,
      body: "Tasks with a penalty you can't quietly drop go to your reviewer instead.", ok: "Delete", danger: true })) {
      await bulk("delete", ids);
    }
  },
};

// --- the bar -------------------------------------------------------------------------------------------------

let bar = null;
function drawBar() {
  if (!sel.size) {
    // Focus was on the bar (an action ran, or Clear): hand it to the list rather than losing it to the page.
    const had = bar?.contains(document.activeElement);
    bar?.remove(); bar = null;
    if (had) (document.querySelector("#view .task .body") || document.getElementById("view"))?.focus();
    return;
  }
  if (!bar) {
    bar = h("div", { class: "bulk-bar", role: "toolbar", "aria-label": "Selected tasks" });
    document.body.append(bar);
  }
  const ids = () => [...sel];
  const act = (label, ic, fn, cls = "") => h("button", { type: "button", class: `ghost ${cls}`, title: label, "aria-label": label,
    onclick: run(async () => { await fn(ids()); clearSelection(); }) }, icon(ic, "ico"), h("span", { class: "bl" }, label));
  fill(bar,
    h("button", { type: "button", class: "ghost", "aria-label": "Clear the selection", title: "Clear (Esc)", onclick: clearSelection }, icon("close")),
    h("span", { class: "bulk-count" }, `${sel.size} selected`), // read out through #live (see sync)
    h("button", { type: "button", class: "ghost small", onclick: () => { for (const li of rows()) sel.add(Number(li.dataset.id)); sync(); } }, "All"),
    h("span", { class: "spacer" }),
    act("Complete", "check", actions.complete),
    act("Date", "upcoming", actions.reschedule),
    act("Move", "folder", actions.move),
    act("Priority", "flag", actions.priority),
    act("Label", "hash", actions.label),
    act("Delete", "trash", actions.delete, "danger"));
}

// --- gestures ------------------------------------------------------------------------------------------------

let swallow = false;
export function initSelect() {
  // Clicks: modifier-click selects; while selecting, a tap toggles. Capture runs before the row's own handler.
  document.addEventListener("click", (e) => {
    const body = e.target.closest?.("#view .task[data-id] .body");
    if (swallow) { swallow = false; if (body) { e.preventDefault(); e.stopPropagation(); } return; }
    if (!body) return;
    const id = Number(body.closest(".task").dataset.id);
    if (e.shiftKey && last != null && selecting()) { e.preventDefault(); e.stopPropagation(); range(id); return; }
    if (e.shiftKey || e.metaKey || e.ctrlKey || selecting()) { e.preventDefault(); e.stopPropagation(); toggle(id); }
  }, true);

  // Long-press on touch selects the row (and starts selecting).
  let timer = 0, x0 = 0, y0 = 0;
  document.addEventListener("touchstart", (e) => {
    const li = e.target.closest?.("#view .task[data-id]");
    if (!li || e.touches.length !== 1 || e.target.closest(".check, .fold")) return;
    x0 = e.touches[0].clientX; y0 = e.touches[0].clientY;
    clearTimeout(timer);
    timer = setTimeout(() => {
      swallow = true;
      toggle(Number(li.dataset.id), true);
      navigator.vibrate?.(12);
    }, 480);
  }, { passive: true });
  const cancel = () => clearTimeout(timer);
  document.addEventListener("touchmove", (e) => {
    if (Math.hypot(e.touches[0].clientX - x0, e.touches[0].clientY - y0) > 8) cancel();
  }, { passive: true });
  document.addEventListener("touchend", cancel);
  document.addEventListener("touchcancel", cancel);
  document.addEventListener("contextmenu", (e) => { if (e.target.closest?.("#view .task[data-id]") && (selecting() || swallow)) e.preventDefault(); });
}

/** Rows in the same list as `li`, in order: for keyboard reordering. */
export function siblings(li) {
  return [...li.parentElement.children].filter((x) => x.matches(".task[data-id]"));
}
