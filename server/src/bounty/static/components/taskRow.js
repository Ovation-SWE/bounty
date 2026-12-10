// One task in a list. Tap the circle to finish, tap the row to open it.
// On touch: swipe right to finish, swipe left to reschedule.

import { RESCHEDULE, canCheck, canUndo, complete, reschedule, undo } from "../lib/actions.js";
import { isSelected } from "../lib/select.js";
import { state } from "../lib/store.js";
import { dayDiff, fmtDuration, fmtPts, fmtTime, fmtWhen, h, icon, repeatText, run } from "../lib/ui.js";
import { openDetail } from "./detail.js";

/** `when`: "time" shows only the clock time (a list already grouped by day), "full" the day and time.
 *  `fold`: a button that shows or hides the task's sub-tasks (see views/common.js). `project`: show the project. */
export function taskRow(t, { when = "full", fold = null, project = true } = {}) {
  const due = t.due ? new Date(t.due) : null;
  const dueText = !due ? null : when === "time" && dayDiff(due) === 0 ? fmtTime(due) : fmtWhen(t.due);
  const meta = h("div", { class: "meta" },
    due ? h("span", { class: t.overdue ? "late" : dayDiff(due) === 0 ? "soon" : "" }, icon("clock", "ico sm"), dueText) : null,
    t.repeat ? h("span", {}, icon("repeat", "ico sm"), repeatText(t.repeat)) : null,
    t.scheduledAt ? h("span", { class: "plan", title: "Planned" }, "▸ ", fmtWhen(t.scheduledAt),
      t.durationMin ? ` · ${fmtDuration(t.durationMin)}` : "") : null,
    t.due && t.penalty && t.status === "open" && !t.penalized ? h("span", { class: "pen", title: "Penalty if missed" },
      sr("penalty "), `−${fmtPts(t.penalty)}`) : null,
    project && t.project ? h("span", { class: "proj" }, sr("project "), t.project) : null,
    ...t.tags.map((x) => h("span", { class: "tag" }, `#${x}`)),
    t.offeredBy ? h("span", {}, `from ${t.offeredBy}`) : null,
    t.status === "done" ? h("span", { class: "status done" }, "awaiting review") : null,
    state.pending?.has(t.id) ? h("span", { class: "status done", title: state.pending.get(t.id).summary }, "change waiting for reviewer") : null,
    t.status === "rejected" ? h("span", { class: "status rejected" }, "rejected") : null,
    t.status === "approved" && t.reviewedAt && state.hasPartner ? h("span", { class: "status" }, "approved") : null);

  const checkable = canCheck(t), undoable = canUndo(t);
  const check = h("button", {
    type: "button", class: `check${due ? "" : " loose"}${t.priority < 4 ? ` p${t.priority}` : ""}`,
    "aria-label": (checkable ? `Finish ${t.title}` : undoable ? `Undo ${t.title}` : t.status) + (t.priority < 4 ? ` (priority ${t.priority})` : ""),
    disabled: !(checkable || undoable),
    onclick: run(() => (checkable ? complete(t) : undo(t))),
  }, icon("check", "ico tick"));

  // Screen readers hear the meta bits as a list ("Go to the gym, 6:00 PM, penalty −20, project Health"), not run together.
  for (const el of [...meta.children].slice(1)) el.before(sr(", "));
  const body = h("button", { type: "button", class: "body", onclick: () => openDetail({ task: t }) },
    h("span", { class: "title" }, t.title), meta.childElementCount ? [sr(", "), meta] : null,
    isSelected(t.id) ? h("span", { class: "sr-only sel-note" }, ", selected") : null);
  const li = h("li", { class: `task ${t.status}${t.overdue ? " overdue" : ""}${isSelected(t.id) ? " selected" : ""}`, id: `task-${t.id}`, dataset: { id: t.id } },
    fold, check, body, h("span", { class: "reward" }, fmtPts(t.points), sr(" points")));
  if (checkable) swipe(li, t);
  return li;
}

// --- swipe -------------------------------------------------------------------------------------------

function swipe(li, t) {
  let x0 = 0, y0 = 0, dx = 0, active = false, locked = false;
  li.addEventListener("touchstart", (e) => {
    if (e.touches.length !== 1) return;
    x0 = e.touches[0].clientX; y0 = e.touches[0].clientY; dx = 0; active = true; locked = false;
  }, { passive: true });
  li.addEventListener("touchmove", (e) => {
    if (!active) return;
    const mx = e.touches[0].clientX - x0, my = e.touches[0].clientY - y0;
    if (!locked) {
      if (Math.abs(my) > 10 && Math.abs(my) > Math.abs(mx)) { active = false; return; } // a scroll
      if (Math.abs(mx) < 10) return;
      locked = true;
    }
    dx = mx;
    li.style.transform = `translateX(${dx}px)`;
    li.dataset.swipe = dx > 0 ? "done" : "later";
  }, { passive: true });
  const end = () => {
    if (!active) return;
    active = false;
    li.style.transform = "";
    delete li.dataset.swipe;
    const w = li.offsetWidth * 0.3;
    if (dx > w) run(() => complete(t))();
    else if (dx < -w) laterMenu(li, t);
  };
  li.addEventListener("touchend", end);
  li.addEventListener("touchcancel", end);
}

const sr = (text) => h("span", { class: "sr-only" }, text);

/** A small menu of reschedule targets, anchored under a row. Arrow keys move, Escape closes (focus goes back to the
 *  row), and Tab away closes it too. */
export function laterMenu(anchor, t) {
  document.querySelector(".later-menu")?.remove();
  const back = anchor.querySelector?.(".body") || anchor;
  const close = (refocus = true) => { menu.remove(); if (refocus && back.isConnected) back.focus(); };
  const menu = h("div", { class: "later-menu", role: "menu", "aria-label": `Reschedule ${t.title}` },
    ...RESCHEDULE.map(([label, day]) => h("button", { type: "button", role: "menuitem",
      onclick: run(async () => { close(); await reschedule([t], day()); }) }, label)),
    h("button", { type: "button", role: "menuitem", onclick: () => { close(false); openDetail({ task: t, focus: "due" }); } }, "Pick a date…"),
    h("button", { type: "button", role: "menuitem", class: "ghost", onclick: () => close() }, "Cancel"));
  const items = () => [...menu.querySelectorAll("button")];
  menu.addEventListener("keydown", (e) => {
    const i = items().indexOf(document.activeElement);
    const to = { ArrowRight: i + 1, ArrowDown: i + 1, ArrowLeft: i - 1, ArrowUp: i - 1, Home: 0, End: items().length - 1 }[e.key];
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); }
    else if (to != null) { e.preventDefault(); e.stopPropagation(); items()[(to + items().length) % items().length].focus(); }
  });
  menu.addEventListener("focusout", (e) => { if (!menu.contains(e.relatedTarget) && e.relatedTarget) close(false); });
  anchor.after(menu);
  menu.querySelector("button").focus();
}
