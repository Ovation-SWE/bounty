// Multi-select and the bulk bar. Hold a row still and let go on a phone; shift-, cmd- or ctrl-click on a desktop, or `x` on
// the focused row. While anything is selected a plain tap toggles rows instead of opening them; Esc clears.
// Every bulk action is one POST /api/tasks/bulk: the server applies each task through its normal path.

import { post } from "./api.js";
import { movedDue, onceKey, undoable } from "./actions.js";
import { act, byPosition, changed, projectTree, sectionsOf, shown, state } from "./store.js";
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

/** What a bulk action will do to task `t`, as patches to show before the server answers. None when only it knows. */
function preview(action, t, { index, ...extra }) {
  switch (action) {
    case "complete": case "delete": return [[t.id, null]];
    case "priority": return shown(t, { priority: extra.priority });
    case "edit": return extra.fields ? shown(t, extra.fields) : [];
    case "reschedule": {
      if (!extra.date) return shown(t, { due: extra.due ?? null });
      const field = extra.field || "due";
      return shown(t, { [field]: movedDue({ due: t[field] }, new Date(`${extra.date}T00:00`)).toISOString() });
    }
    case "move": {
      const out = shown(t, extra);
      if (index == null) return out;
      // dropped at a place in the list: a position between its new neighbours, until the server numbers them
      const to = { ...t, ...out[0][1] };
      const sibs = state.tasks.filter((x) => x.id !== t.id && x.status === "open" && x.projectId === to.projectId
        && x.sectionId === to.sectionId && x.parentId === to.parentId).sort(byPosition);
      const before = sibs[index - 1]?.position, after = sibs[index]?.position;
      out[0][1].position = before == null ? (after ?? 0) - 1 : after == null ? before + 1 : (before + after) / 2;
      return out;
    }
    default: return [];
  }
}

/** Run one bulk action and say what happened. Returns the server's answer. */
export async function bulk(action, ids, extra = {}) {
  const patches = ids.map((id) => state.tasks.find((t) => t.id === id)).filter(Boolean)
    .flatMap((t) => preview(action, t, extra));
  const r = await act(patches, () => post("/api/tasks/bulk", { action, ids, idem_key: onceKey(action), ...extra }));
  const failed = r.results.filter((x) => !x.ok);
  const bits = [`${r.ok} of ${r.results.length} ${verb[action] || "changed"}`];
  if (failed.length) bits.push(`${failed.length} failed: ${failed[0].error}`);
  toast(r.results.length === 1 && !failed.length ? cap(verb[action] || "Done") : bits.join(", "));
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
  return pick("Reschedule to", items).then((v) => (v === "pick" ? pickDate("Reschedule to", dayKey(d)) : v));
}

/** A calendar for any other day (the browser's own date picker): resolves to "YYYY-MM-DD", or undefined. */
export function pickDate(title, value = "") {
  return new Promise((resolve) => {
    let out;
    const input = h("input", { type: "date", value, "aria-label": title, required: true });
    const dlg = h("dialog", { class: "ask", "aria-label": title }, h("form", { method: "dialog" }, h("h3", {}, title), input,
      h("div", { class: "row end" }, h("button", { value: "cancel", class: "ghost", formnovalidate: true }, "Cancel"),
        h("button", { value: "ok", class: "primary" }, "Move"))));
    dlg.addEventListener("close", () => { if (dlg.returnValue === "ok" && input.value) out = input.value; dlg.remove(); resolve(out); });
    showModal(dlg);
    input.focus();
    try { input.showPicker?.(); } catch { /* needs a user gesture in some browsers: the field is there */ }
  });
}

// --- the actions, for the bar and the keyboard -------------------------------------------------------------

const tasksOf = (ids) => ids.map((id) => state.tasks.find((t) => t.id === id)).filter(Boolean);

export const actions = {
  complete: (ids) => bulk("complete", ids),
  async reschedule(ids) {
    const day = await pickDay();
    if (day === undefined) return;
    await undoable(tasksOf(ids), () => bulk("reschedule", ids, day === null ? { due: null } : { date: day }));
  },
  async move(ids) {
    const to = await pickPlace();
    if (to) await undoable(tasksOf(ids), () => bulk("move", ids, to));
  },
  async priority(ids) {
    const p = await pick("Priority", PRIORITIES.map(([n, label]) => ({ label, value: n })));
    if (p) await undoable(tasksOf(ids), () => bulk("priority", ids, { priority: p }));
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
      body: "An overdue task still counts as missed for your partner.", ok: "Delete", danger: true })) {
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
    h("span", { class: "bulk-count" }, String(sel.size), h("span", { class: "bl" }, " selected")), // read out through #live (see sync)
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

let swallowUntil = 0;
/** A finger held still on a row and let go (lib/dnd.js): select it, and don't let the tap that follows open it. */
export function pressSelect(id) {
  swallowUntil = Date.now() + 500;
  toggle(id, !sel.has(id));
}

export function initSelect() {
  // Clicks: modifier-click selects; while selecting, a tap toggles. Capture runs before the row's own handler.
  // (On a phone, holding a row and letting go selects it: lib/dnd.js, which owns holds because holding then moving drags.)
  document.addEventListener("click", (e) => {
    const body = e.target.closest?.("#view .task[data-id] .body");
    if (Date.now() < swallowUntil) { if (body) { e.preventDefault(); e.stopPropagation(); } return; }
    if (!body) return;
    const id = Number(body.closest(".task").dataset.id);
    if (e.shiftKey && last != null && selecting()) { e.preventDefault(); e.stopPropagation(); range(id); return; }
    if (e.shiftKey || e.metaKey || e.ctrlKey || selecting()) { e.preventDefault(); e.stopPropagation(); toggle(id); }
  }, true);
}

/** Rows in the same list as `li`, in order: for keyboard reordering. */
export function siblings(li) {
  return [...li.parentElement.children].filter((x) => x.matches(".task[data-id]"));
}
