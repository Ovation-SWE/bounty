// Drag and drop with a mouse or pen (touch scrolls, swipes and long-presses instead). Drag a task row or a
// calendar chip onto anything marked data-drop:
//
//   section:<projectId>:<sectionId or 0>   into that project and section, at the place it's dropped (reorders)
//   project:<projectId or 0>               into that project (the sidebar's projects)
//   day:<YYYY-MM-DD>                       reschedule to that day, same time of day
//   priority:<1-4>                         set the priority (a board by priority)
//
// Dragging a selected row carries the whole selection. Each drop is one bulk call, so edits that ease a
// penalty wait for the reviewer like any other. The keyboard does the same with m (move), d (date), 1-4 and
// Alt+Up/Down (see app.js).

import { state } from "./store.js";
import { bulk, clearSelection, isSelected, selectedIds } from "./select.js";

const DRAGGABLE = "#view .task[data-id], #view .cal-chip[data-id]";
let start = null, drag = null;

export function initDrag() {
  document.addEventListener("pointerdown", (e) => {
    if (e.pointerType === "touch" || e.button !== 0) return;
    const el = e.target.closest?.(DRAGGABLE);
    if (!el || e.target.closest("input, textarea, select, .check, .fold") || el.classList.contains("approved")) return;
    start = { el, x: e.clientX, y: e.clientY };
  });
  document.addEventListener("pointermove", (e) => {
    if (!start) return;
    if (!drag) {
      if (Math.hypot(e.clientX - start.x, e.clientY - start.y) < 6) return;
      begin(start.el, e);
    }
    e.preventDefault(); // no text selection while dragging
    move(e);
  });
  document.addEventListener("pointerup", (e) => {
    const d = drag;
    start = null;
    if (!d) return;
    finish();
    // the click that follows a drag must not open the task
    document.addEventListener("click", (c) => { c.preventDefault(); c.stopPropagation(); }, { capture: true, once: true });
    setTimeout(() => drop(d, e).catch(() => {}), 0);
  });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && drag) { finish(); start = null; } });
}

function begin(el, e) {
  const id = Number(el.dataset.id);
  const ids = isSelected(id) ? selectedIds() : [id];
  const r = el.getBoundingClientRect();
  const ghost = el.cloneNode(true);
  ghost.classList.add("drag-ghost");
  ghost.removeAttribute("id");
  ghost.style.width = `${r.width}px`;
  if (ids.length > 1) ghost.dataset.count = String(ids.length);
  document.body.append(ghost);
  el.classList.add("dragging");
  document.body.classList.add("is-dragging");
  drag = { el, ids, ghost, dx: e.clientX - r.left, dy: e.clientY - r.top, target: null, index: null, line: null };
}

function move(e) {
  drag.ghost.style.transform = `translate(${e.clientX - drag.dx}px, ${e.clientY - drag.dy}px)`;
  const under = document.elementFromPoint(e.clientX, e.clientY);
  const target = under?.closest?.("[data-drop]") || null;
  if (target !== drag.target) {
    drag.target?.classList.remove("drop-on");
    target?.classList.add("drop-on");
    drag.target = target;
  }
  drag.line?.remove();
  drag.line = null;
  drag.index = null;
  if (target?.dataset.drop.startsWith("section:")) {
    const ul = target.querySelector("ul.tasks");
    const rows = ul ? [...ul.children].filter((x) => x.matches(".task[data-id]") && x !== drag.el) : [];
    let i = rows.findIndex((x) => { const b = x.getBoundingClientRect(); return e.clientY < b.top + b.height / 2; });
    if (i < 0) i = rows.length;
    drag.index = i;
    drag.line = document.createElement("li");
    drag.line.className = "drop-line";
    drag.line.setAttribute("aria-hidden", "true");
    if (ul) (rows[i] ? rows[i].before(drag.line) : ul.append(drag.line));
  }
}

function finish() {
  if (!drag) return;
  drag.ghost.remove();
  drag.line?.remove();
  drag.el.classList.remove("dragging");
  drag.target?.classList.remove("drop-on");
  document.body.classList.remove("is-dragging");
  drag = null;
}

async function drop(d) {
  if (!d.target) return;
  const [kind, a, b] = d.target.dataset.drop.split(":");
  await place(kind, a, b, d.ids, d.index);
  if (d.ids.length > 1) clearSelection();
}

/** Do what a drop does: also used by keyboard moves. */
export async function place(kind, a, b, ids, index = null) {
  if (kind === "section") {
    await bulk("move", ids, { projectId: Number(a) || null, sectionId: Number(b) || null, ...(index != null && ids.length === 1 ? { index } : {}) });
  } else if (kind === "project") {
    await bulk("move", ids, { projectId: Number(a) || null });
  } else if (kind === "priority") {
    await bulk("priority", ids, { priority: Number(a) });
  } else if (kind === "day") {
    // The calendar moves what put a task on it: its planned time if it has one, else its due time.
    const planned = ids.filter((id) => state.tasks.find((t) => t.id === id)?.scheduledAt);
    const due = ids.filter((id) => !planned.includes(id));
    if (due.length) await bulk("reschedule", due, { date: a });
    if (planned.length) await bulk("reschedule", planned, { date: a, field: "scheduledAt" });
  }
}
