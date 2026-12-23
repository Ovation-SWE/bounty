// The task menu: right-click a task (or press the Menu key / Shift+F10 on it) for what drag and drop does, as a
// list you click: finish, open, start, a date, a priority, points, move, give, delete. The keyboard's and the
// mouse's way to everything in the dock (WCAG 2.5.7). Date, priority, points and move changes offer Undo.

import { RESCHEDULE, canCheck, complete, reschedule, stepPoints, undoable } from "../lib/actions.js";
import { canGive, givable, giveTask } from "../lib/people.js";
import { actions as bulkActions, bulk, pickDate } from "../lib/select.js";
import { changed, state } from "../lib/store.js";
import { ask, fmtPts, h, icon, run } from "../lib/ui.js";
import { openDetail } from "./detail.js";
import { startWork } from "./work.js";

const ROW = "#view .task[data-id], #view .cal-chip[data-id]";
let menu = null, lastPointer = "mouse";

export function closeTaskMenu(refocus = null) {
  menu?.remove();
  menu = null;
  if (refocus?.isConnected) refocus.focus();
}

/** Open the menu for task `t` at (x, y); focus goes back to `back` when it closes. */
export function taskMenu(t, x, y, back = null) {
  closeTaskMenu();
  const mine = t.userId === state.me?.id, open = t.status === "open";
  const act = (label, fn, extra = {}) => h("button", { type: "button", role: "menuitem", class: extra.cls || "",
    onclick: run(async () => { closeTaskMenu(extra.refocus === false ? null : back); await fn(); }) },
  extra.ico ? icon(extra.ico, "ico sm") : null, label);
  const group = (label, ...items) => h("div", { class: "ctx-group", role: "group", "aria-label": label },
    h("span", { class: "ctx-label muted small", "aria-hidden": "true" }, label), h("div", { class: "ctx-row" }, ...items));
  const one = [t];
  menu = h("div", { class: "ctx-menu", role: "menu", "aria-label": `Task: ${t.title}` },
    h("div", { class: "ctx-row" },
      canCheck(t) ? act("Finish", () => complete(t), { ico: "check", cls: "good" }) : null,
      act("Open", () => openDetail({ task: t }), { refocus: false }),
      mine && open ? act("Start 5 min", () => startWork(t, 5), { ico: "play" }) : null),
    mine && open ? group("Due",
      ...RESCHEDULE.map(([label, day]) => act(label, () => reschedule(one, day()))),
      act("Pick…", async () => {
        const v = await pickDate(`Due date for “${t.title}”`, t.due ? t.due.slice(0, 10) : "");
        if (v) await reschedule(one, new Date(`${v}T00:00`));
      }, { refocus: false })) : null,
    mine && open ? group("Priority", ...[1, 2, 3, 4].map((p) => act(p === 4 ? "None" : `P${p}`,
      () => undoable(one, () => bulk("priority", [t.id], { priority: p }), p === 4 ? "No priority" : `Priority P${p}`), { cls: `p${p}${t.priority === p ? " on" : ""}` }))) : null,
    mine && open ? group(`Points: ${fmtPts(t.points || 0)}`,
      act("− Fewer", () => stepPoints(one, -1)), act("More", () => stepPoints(one, 1), { ico: "plus" })) : null,
    mine ? h("div", { class: "ctx-row" },
      open ? act("Move to…", () => bulkActions.move([t.id]), { ico: "folder", refocus: false }) : null,
      mine && canGive(t) ? act("Give to…", () => giveDialog(t), { ico: "user", refocus: false }) : null,
      act("Delete", () => bulkActions.delete([t.id]), { ico: "trash", cls: "bad", refocus: false })) : null);
  document.body.append(menu);
  // where the pointer is, kept on the screen
  const r = menu.getBoundingClientRect();
  menu.style.left = `${Math.max(4, Math.min(x, innerWidth - r.width - 4))}px`;
  menu.style.top = `${Math.max(4, Math.min(y, innerHeight - r.height - 4))}px`;
  const items = () => [...menu.querySelectorAll("button")];
  menu.addEventListener("keydown", (e) => {
    const all = items(), i = all.indexOf(document.activeElement);
    const to = { ArrowDown: i + 1, ArrowRight: i + 1, ArrowUp: i - 1, ArrowLeft: i - 1, Home: 0, End: all.length - 1 }[e.key];
    if (e.key === "Escape" || e.key === "Tab") { e.preventDefault(); e.stopPropagation(); closeTaskMenu(back); }
    else if (to != null) { e.preventDefault(); e.stopPropagation(); all[(to + all.length) % all.length].focus(); }
  });
  items()[0]?.focus();
}

async function giveDialog(t) {
  const people = await givable();
  const to = await ask({ title: `Give “${t.title}”`, input: "For", ok: "Give",
    options: [["anyone", "Anyone: put it up for grabs"], ...people.map((p) => [p.id, `${p.name} (they accept or not)`])],
    body: "It stays on your list until they take it. A person can change the points or the penalty when they accept." });
  if (!to) return;
  await giveTask(t, to === "anyone" ? "anyone" : Number(to));
  await changed();
}

/** Right-click (with a mouse or pen; on touch a long press drags instead) or the Menu key on a task row. */
export function initTaskMenu() {
  document.addEventListener("pointerdown", (e) => {
    lastPointer = e.pointerType || "mouse";
    if (menu && !menu.contains(e.target)) closeTaskMenu();
  }, true);
  document.addEventListener("contextmenu", (e) => {
    const row = e.target.closest?.(ROW);
    if (!row || e.defaultPrevented || e.target.closest("input, textarea, a, .cycler")) return;
    const keyboard = e.button !== 2 || (e.clientX === 0 && e.clientY === 0);
    if (!keyboard && lastPointer === "touch") return;
    const t = state.tasks.find((x) => x.id === Number(row.dataset.id));
    if (!t) return;
    e.preventDefault();
    const back = row.querySelector(".body") || row;
    const r = row.getBoundingClientRect();
    taskMenu(t, keyboard ? r.left + 24 : e.clientX, keyboard ? r.bottom : e.clientY, back);
  });
  addEventListener("scroll", () => closeTaskMenu(), true);
  addEventListener("hashchange", () => closeTaskMenu());
}

