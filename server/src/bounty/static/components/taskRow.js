// One task in a list. Tap the circle to finish, tap the row to open it.
// On touch: swipe right to finish; swipe left and the task turns into a ball you drop on a day, the clock, a
// priority or a project (lib/dnd.js). Hold it still to pick it up the same way (or let go to select it).
// The flag and the points on the row are cyclers: click or tap steps up (priority up, points to the next step of
// the effort scale), right-click, shift-click or a flick down steps down, and both wrap around at the ends.

import { RESCHEDULE, canCheck, canUndo, complete, reschedule, save, undo } from "../lib/actions.js";
import { liftFromSwipe } from "../lib/dnd.js";
import { isSelected } from "../lib/select.js";
import { state } from "../lib/store.js";
import { dayDiff, fmtDuration, fmtPts, fmtTime, fmtWhen, h, icon, repeatText, run, toast } from "../lib/ui.js";
import { openDetail } from "./detail.js";
import { startButton } from "./work.js";
import { DIFFICULTY, PRIORITY_NAMES, cycler, pointsDown, pointsUp, priorityDown, priorityUp, settle } from "./pickers.js";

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
    t.firstStep && t.status === "open" ? h("span", { class: "step" }, sr("first step "), `Next: ${t.firstStep}`) : null,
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
    fold, check, body, checkable && t.firstStep ? startButton(t) : null, ...(checkable ? cyclers(t, check) : [h("span", { class: "reward" }, fmtPts(t.points), sr(" points"))]));
  if (checkable) swipe(li, t);
  return li;
}

// --- priority and points, a click away -----------------------------------------------------------------

/** The flag (priority) and the points (difficulty) buttons. Quick clicks show at once and save once they stop. */
function cyclers(t, check) {
  let prio = t.priority || 4, pts = t.points;
  const flag = h("button", { type: "button", class: `prio-btn p${prio}`, "aria-label": "Priority" }, icon("flag", "ico sm"));
  const reward = h("button", { type: "button", class: "reward pts-btn" });
  const showFlag = () => {
    flag.className = `prio-btn cycler p${prio}`;
    flag.setAttribute("aria-label", `Priority of ${t.title}: ${PRIORITY_NAMES[prio]}. Click to raise, right-click to lower.`);
    flag.title = `${PRIORITY_NAMES[prio]} · click ↑ · right-click ↓`;
    check.className = check.className.replace(/ p\d/g, "") + (prio < 4 ? ` p${prio}` : "");
  };
  const showPts = () => {
    reward.replaceChildren(fmtPts(pts), sr(" points"));
    reward.setAttribute("aria-label", `${fmtPts(pts)} points (${DIFFICULTY(pts)}) for ${t.title}. Click for more, right-click for fewer.`);
    reward.title = `${DIFFICULTY(pts)} · click ↑ · right-click ↓`;
  };
  const savePrio = settle(() => prio !== t.priority && save(t, { priority: prio }, { quiet: true }).catch((e) => toastErr(e)));
  const savePts = settle(() => pts !== t.points && save(t, { points: pts }, { quiet: true }).catch((e) => toastErr(e)));
  cycler(flag, (dir) => { prio = dir > 0 ? priorityUp(prio) : priorityDown(prio); showFlag(); bump(flag); savePrio(); });
  cycler(reward, (dir) => { pts = dir > 0 ? pointsUp(pts) : pointsDown(pts); showPts(); bump(reward); savePts(); });
  showFlag(); showPts();
  return [flag, reward];
}

const bump = (el) => { el.classList.remove("bump"); void el.offsetWidth; el.classList.add("bump"); };
const toastErr = (e) => toast(e.message);

// --- swipe -------------------------------------------------------------------------------------------

function swipe(li, t) {
  let x0 = 0, y0 = 0, dx = 0, active = false, locked = false;
  li.addEventListener("touchstart", (e) => {
    if (e.touches.length !== 1) return;
    x0 = e.touches[0].clientX; y0 = e.touches[0].clientY; dx = 0; active = true; locked = false;
  }, { passive: true });
  li.addEventListener("touchmove", (e) => {
    if (!active) return;
    if (li.classList.contains("lifted") || document.body.classList.contains("is-dragging")) {
      // held and picked up (lib/dnd.js): the drag owns this touch now, not the swipe
      active = false; dx = 0; li.style.transform = ""; delete li.dataset.swipe;
      return;
    }
    const mx = e.touches[0].clientX - x0, my = e.touches[0].clientY - y0;
    if (!locked) {
      if (Math.abs(my) > 10 && Math.abs(my) > Math.abs(mx)) { active = false; return; } // a scroll
      if (Math.abs(mx) < 10) return;
      locked = true;
    }
    dx = mx;
    if (dx < -56) { // far enough to the left: the row lets go and becomes the ball under the finger
      active = false;
      li.style.transform = "";
      delete li.dataset.swipe;
      liftFromSwipe(li, e.touches[0].clientX, e.touches[0].clientY);
      return;
    }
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
