// Drag and drop, with a mouse, a pen or a finger. Pick up a task row or a calendar chip and it shrinks into a ball
// that follows the pointer, and the dock (components/dock.js) opens with targets for the date, the time (an analog
// clock), priority, project, give (to a person or anyone), finish, open and delete. Besides the dock, a ball can go onto:
//
//   another task, across its middle             it becomes that task's sub-task
//   section:<projectId>:<sectionId or 0>        into that project and section, at the place it's dropped (reorders)
//   project:<projectId or 0>                    into that project (the sidebar's projects)
//   day:<YYYY-MM-DD>                            reschedule to that day, same time of day
//   priority:<1-4>                              set the priority (a board by priority)
//
// A mouse picks a task up by dragging it. A finger picks it up by holding it still for a moment, then moving
// (holding and letting go selects it instead), or by swiping it left (components/taskRow.js). A label beside the
// ball always says what letting go will do. Dragging a selected row carries the whole selection. Each drop goes
// through the normal paths. The add buttons ([data-add-ball], the sidebar's and the tab bar's +) drag too: drop the
// new ball on a day, the clock, a priority, a project or a list and quick add opens with that already chosen.
// A captured line (the inbox's "needs points") drags too: drop it on a points value to make it a task, or hold on
// one and carry it on to a day, the clock or a project. Files dragged from the computer
// onto a row are attached to that task. The keyboard does the same with m, d, 1-4 and Alt+Up/Down (app.js).

import { closeDock, dayFor, dockState, flipProjects, openDock, setField, stickDay, stickPoints, targetAt as dockTarget, whenFor } from "../components/dock.js";
import { fileCapture, setPoints } from "../views/lists.js";
import { openDetail } from "../components/detail.js";
import { openQuickAdd, presetFrom } from "../components/quickAdd.js";
import { onDay } from "../components/pickers.js";
import { upload } from "../components/taskExtras.js";
import { complete, reschedule, saveEach, undoable } from "./actions.js";
import { del } from "./api.js";
import { giveTask } from "./people.js";
import { changed, state } from "./store.js";
import { actions as bulkActions, bulk, clearSelection, isSelected, pressSelect, selectedIds } from "./select.js";
import { dayKey, fmtDate, fmtPts, h, toast } from "./ui.js";

const DRAGGABLE = "#view .task[data-id], #view .cal-chip[data-id], #view .task[data-capture], [data-add-ball]";
const NO_DRAG = "input, textarea, select, a, .check, .fold, .cycler, .set-points";
const HOLD_MS = 320, DWELL_MS = 260;
let start = null, touch = null, drag = null, eatClicks = 0, scrollRaf = 0;

const taskOf = (id) => state.tasks.find((t) => t.id === id);
// A bump under the finger: the Android app's haptics (a WebView can't vibrate by itself), else the browser's.
const vibrate = (ms, kind = ms >= 10 ? "lift" : "tick") => {
  try { if (window.BountyAndroid?.haptic) window.BountyAndroid.haptic(kind); else navigator.vibrate?.(ms); } catch { /* fine */ }
};

export function initDrag() {
  // --- mouse and pen ---
  document.addEventListener("pointerdown", (e) => {
    if (e.pointerType === "touch" || e.button !== 0 || drag) return;
    const el = e.target.closest?.(DRAGGABLE);
    if (!el || e.target.closest(NO_DRAG) || el.classList.contains("approved")) return;
    start = { el, x: e.clientX, y: e.clientY };
  });
  document.addEventListener("pointermove", (e) => {
    if (!start || e.pointerType === "touch") return;
    if (!drag) {
      if (Math.hypot(e.clientX - start.x, e.clientY - start.y) < 6) return;
      begin(start.el, e.clientX, e.clientY);
    }
    e.preventDefault(); // no text selection while dragging
    move(e.clientX, e.clientY);
  });
  document.addEventListener("pointerup", (e) => {
    if (e.pointerType === "touch") return;
    start = null;
    if (drag) end(true);
  });

  // --- touch: hold still, then move ---
  document.addEventListener("touchstart", (e) => {
    if (e.touches.length !== 1 || drag) { cancelTouch(); return; }
    const el = e.target.closest?.(DRAGGABLE);
    if (!el || e.target.closest(NO_DRAG) || el.classList.contains("approved")) return;
    const p = e.touches[0];
    touch = { el, x: p.clientX, y: p.clientY, held: false };
    touch.timer = setTimeout(() => {
      if (!touch) return;
      touch.held = true;
      el.classList.add("lifted"); // it rises under the finger: move to drag it, let go to select it
      vibrate(10);
    }, HOLD_MS);
  }, { passive: true });
  document.addEventListener("touchmove", (e) => {
    const p = e.touches[0];
    if (drag) { if (e.cancelable) e.preventDefault(); move(p.clientX, p.clientY); return; }
    if (!touch) return;
    const dist = Math.hypot(p.clientX - touch.x, p.clientY - touch.y);
    if (!touch.held) { if (dist > 8) cancelTouch(); return; } // a scroll or a swipe
    if (dist > 6) {
      if (e.cancelable) e.preventDefault();
      touch.el.classList.remove("lifted");
      begin(touch.el, p.clientX, p.clientY);
      move(p.clientX, p.clientY);
    }
  }, { passive: false });
  document.addEventListener("touchend", () => {
    if (drag) { end(true); touch = null; return; }
    if (touch?.held) {
      eatClicks = Date.now() + 500;
      if (touch.el.matches("[data-add-ball]")) openQuickAdd(); else pressSelect(Number(touch.el.dataset.id));
    }
    cancelTouch();
  });
  document.addEventListener("touchcancel", () => { if (drag) end(false); cancelTouch(); });
  // A long press on a phone opens the browser's menu or selects text: not on a task.
  document.addEventListener("contextmenu", (e) => { if ((touch || drag) && e.target.closest?.(DRAGGABLE)) e.preventDefault(); });

  // The click that follows a drag or a hold must not open the task.
  document.addEventListener("click", (e) => {
    if (Date.now() < eatClicks && e.target.closest?.(DRAGGABLE)) { e.preventDefault(); e.stopPropagation(); }
  }, true);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && drag) { e.stopPropagation(); end(false); start = null; } }, true);

  // --- files from the computer, dropped on a row ---
  document.addEventListener("dragover", (e) => {
    const row = e.target.closest?.("#view .task[data-id]");
    if (!row || !e.dataTransfer?.types.includes("Files")) return;
    e.preventDefault();
    for (const x of document.querySelectorAll(".file-on")) if (x !== row) x.classList.remove("file-on");
    row.classList.add("file-on");
  });
  document.addEventListener("dragleave", (e) => e.target.closest?.(".file-on")?.classList.remove("file-on"));
  document.addEventListener("drop", (e) => {
    const row = e.target.closest?.("#view .task[data-id]");
    for (const x of document.querySelectorAll(".file-on")) x.classList.remove("file-on");
    if (!row || !e.dataTransfer?.files.length) return;
    e.preventDefault();
    attach(Number(row.dataset.id), [...e.dataTransfer.files]).catch((err) => toast(err.message));
  });
}

function cancelTouch() {
  if (!touch) return;
  clearTimeout(touch.timer);
  touch.el.classList.remove("lifted");
  touch = null;
}

/** A swipe to the left (taskRow.js) hands the row over mid-gesture: it becomes the ball under the finger. */
export function liftFromSwipe(el, x, y) {
  if (drag) return;
  cancelTouch();
  touch = { el, x, y, held: true };
  vibrate(10);
  begin(el, x, y);
  move(x, y);
}

async function attach(id, files) {
  for (const f of files) await upload(id, f, () => {});
  toast(`Attached ${files.length === 1 ? files[0].name : `${files.length} files`}`);
  await changed();
}

// --- the drag ---------------------------------------------------------------------------------------------------

function begin(el, x, y) {
  const fresh = el.matches("[data-add-ball]");
  const capture = el.matches("[data-capture]")
    ? { id: Number(el.dataset.capture), text: el.dataset.text, capture: true, title: el.dataset.text, points: 0, priority: 4,
      status: "open", suggested: Number(el.dataset.suggested) ? { points: Number(el.dataset.suggested), basis: el.dataset.basis } : null } : null;
  const id = Number(el.dataset.id);
  const ids = fresh || capture ? [] : isSelected(id) ? selectedIds() : [id];
  const tasks = capture ? [capture] : ids.map(taskOf).filter(Boolean);
  const t = fresh ? { title: "New task", priority: 4 } : tasks[0] || {};
  const r = el.getBoundingClientRect();
  // The row's outline shrinks into a ball under the pointer, showing the points it pays.
  const ghost = h("div", { class: `drag-ghost p${t.priority || 4}`, "aria-hidden": "true" },
    h("span", { class: "ghost-title" }, t.title || ""), h("span", { class: "ball-pts" }, fresh ? "+" : capture ? "?" : fmtPts(t.points || 0)));
  if (ids.length > 1) ghost.dataset.count = String(ids.length);
  ghost.style.width = `${r.width}px`; ghost.style.height = `${r.height}px`;
  ghost.style.transform = `translate(${r.left}px, ${r.top}px)`;
  const label = h("div", { class: "drag-label", "aria-hidden": "true" });
  document.body.append(ghost, label);
  requestAnimationFrame(() => { ghost.classList.add("ball"); ghost.style.width = ""; ghost.style.height = ""; });
  setTimeout(() => ghost.classList.add("settled"), 200);
  el.classList.add("dragging");
  document.body.classList.add("is-dragging");
  openDock(tasks, y, { fresh, capture: Boolean(capture) });
  drag = { el, ids, tasks, fresh, capture, ghost, label, x, y, target: null, hit: null, index: null, line: null, dwell: null };
  scrollLoop();
}

/** The pointer moved. A mouse can report many moves per frame: the page is measured and drawn once for all of them. */
function move(x, y) {
  drag.x = x; drag.y = y;
  drag.raf ||= requestAnimationFrame(() => { if (drag) { drag.raf = 0; track(); } });
}

function track() {
  const { x, y } = drag;
  const t0 = drag.tasks[0]; // measure first, then change: the other way round lays the page out twice
  const hit = dockTarget(x, y, t0) || listTarget(x, y);
  drag.ghost.style.transform = `translate(${x - 22}px, ${y - 22}px)`;
  const el = hit?.el || null;
  if (el !== drag.target) {
    drag.target?.classList.remove("drop-on", "nest-on");
    if (el) el.classList.add(hit.kind === "nest" ? "nest-on" : "drop-on");
    drag.target = el;
    dwell(hit);
  }
  drag.hit = hit;
  let text = hit?.label || (drag.fresh ? "Drop on a day, a time or a project" : "Drop on a target");
  if (drag.fresh && hit && hit.kind !== "drop") text = `New task: ${{ project: hit.value === "0" ? "Inbox" : text.replace(/^Move to /, "") }[hit.kind] ?? text}`;
  if (hit?.kind === "day" && hit.value !== "none") text += " · hold, then the clock for a time";
  if (hit?.kind === "clock" && dockState.field === "scheduledAt") text = `Plan for ${text}`;
  if (text !== drag.said) drag.label.textContent = text;
  drag.label.classList.toggle("idle", !hit);
  if (text !== drag.said) { drag.said = text; drag.wide = drag.label.offsetWidth; }
  const lx = Math.min(x + 30, document.documentElement.clientWidth - drag.wide - 8);
  drag.label.style.transform = `translate(${Math.max(8, lx)}px, ${y - 46}px)`;
}

/** Hovering a day or the Deadline / Plan switch for a moment makes it stick. */
function dwell(hit) {
  clearTimeout(drag.dwell);
  clearInterval(drag.flip);
  if (hit?.kind === "pnav") { // the carousel's edges: turn a page soon, then keep turning while the ball stays
    const dir = Number(hit.value);
    drag.dwell = setTimeout(() => {
      const turn = () => { flipProjects(dir); vibrate(6); if (drag) track(); };
      turn();
      drag.flip = setInterval(turn, 700);
    }, 280);
    return;
  }
  if (hit?.kind === "day" && hit.value !== "none" && dockState.day !== hit.value) {
    drag.dwell = setTimeout(() => { stickDay(hit.value); vibrate(8); }, DWELL_MS);
  } else if (hit?.kind === "points" && dockState.points !== Number(hit.value)) {
    drag.dwell = setTimeout(() => { stickPoints(Number(hit.value)); vibrate(8); }, DWELL_MS);
  } else if (hit?.kind === "field" && dockState.field !== hit.value) {
    drag.dwell = setTimeout(() => { setField(hit.value); vibrate(8); }, DWELL_MS);
  }
}

/** Under the pointer in the page: a task to nest under, else a [data-drop] target (with a reorder line). */
function listTarget(x, y) {
  const noLine = () => { drag.line?.remove(); drag.line = null; drag.index = null; };
  const under = document.elementFromPoint(x, y);
  const row = drag.fresh || drag.capture ? null : under?.closest?.("#view .task[data-id]");
  if (row && !drag.ids.includes(Number(row.dataset.id)) && !drag.el.contains(row) && !drag.el.matches(".cal-chip")) {
    const b = row.getBoundingClientRect(), rel = (y - b.top) / b.height;
    if (rel > 0.25 && rel < 0.75) {
      noLine();
      const title = row.querySelector(".title")?.textContent || "this task";
      return { kind: "nest", value: Number(row.dataset.id), el: row, label: `Make a sub-task of “${title}”` };
    }
  }
  const target = under?.closest?.("[data-drop]");
  if (!target) { noLine(); return null; }
  const [kind, a] = target.dataset.drop.split(":");
  if (kind === "section") {
    const ul = target.querySelector("ul.tasks");
    const rows = ul ? [...ul.children].filter((r) => r.matches(".task[data-id]") && r !== drag.el) : [];
    let i = 0; // the first row whose middle is below the pointer; rows run down the page, so halving finds it
    for (let end = rows.length; i < end;) {
      const m = (i + end) >> 1, b = rows[m].getBoundingClientRect();
      if (y < b.top + b.height / 2) end = m; else i = m + 1;
    }
    drag.index = i;
    if (ul) {
      drag.line ||= h("li", { class: "drop-line", "aria-hidden": "true" });
      const next = rows[i] || null;
      if (drag.line.parentElement !== ul || drag.lineAt !== next) { ul.insertBefore(drag.line, next); drag.lineAt = next; }
    } else { drag.line?.remove(); drag.line = null; }
  } else noLine();
  const day = kind === "day" ? fmtDate(new Date(`${a}T00:00`), { weekday: "short", day: "numeric", month: "short" }) : "";
  const label = drag.fresh
    ? { section: "Add a task here", project: "Add a task to this project", day: `Add a task for ${day}`, priority: "Add a task with this priority" }[kind]
    : { section: "Move here", project: "Move to this project", day: `Move to ${day}`, priority: a === "4" ? "No priority" : `Priority ${a}` }[kind];
  return { kind: "drop", value: target.dataset.drop, el: target, label };
}

/** While dragging near the top or bottom of the page (not over the dock), the page scrolls. */
function scrollLoop() {
  cancelAnimationFrame(scrollRaf);
  const tick = () => {
    if (!drag) return;
    if (!drag.hit || drag.hit.kind !== "day") {
      const edge = 56, overDock = document.elementFromPoint(drag.x, drag.y)?.closest?.(".dock");
      if (!overDock) {
        if (drag.y < edge) scrollBy(0, -Math.ceil((edge - drag.y) / 4));
        else if (drag.y > innerHeight - edge) scrollBy(0, Math.ceil((drag.y - innerHeight + edge) / 4));
      }
    }
    scrollRaf = requestAnimationFrame(tick);
  };
  scrollRaf = requestAnimationFrame(tick);
}

/** Finish the drag: drop (`apply`) or cancel. */
function end(apply) {
  const d = drag;
  if (!d) return;
  if (d.raf) { cancelAnimationFrame(d.raf); if (apply) track(); } // the last move counts for where it lands
  drag = null;
  cancelAnimationFrame(scrollRaf);
  clearTimeout(d.dwell);
  clearInterval(d.flip);
  d.ghost.remove(); d.label.remove();
  d.line?.remove();
  d.el.classList.remove("dragging");
  d.target?.classList.remove("drop-on", "nest-on");
  document.body.classList.remove("is-dragging");
  const field = dockState.field, stuck = dockState.points;
  closeDock();
  eatClicks = Date.now() + 400;
  if (!apply || !d.hit) return;
  drop(d, field, stuck).catch((err) => toast(err.message));
}

async function drop(d, field, stuck = null) {
  const { hit, ids, tasks } = d;
  if (d.fresh) return openQuickAdd("", { preset: freshPreset(hit, field) });
  if (d.capture) return dropCapture(d.capture, hit, field, stuck);
  // finishing has its own Undo, deleting asks first; everything else can be put back from the toast
  if (["act", "field", "pnav", "give"].includes(hit.kind)) return apply(d, field, stuck);
  return undoable(tasks, () => apply(d, field, stuck));
}

async function apply(d, field, stuck) {
  const { hit, ids, tasks } = d;
  // points that stuck on the way go with any drop
  if (stuck != null && hit.kind !== "points" && !(hit.kind === "act" && hit.value === "delete")) await bulk("edit", ids, { fields: { points: stuck } });
  const one = tasks.length === 1 ? tasks[0] : null;
  switch (hit.kind) {
    case "act":
      if (hit.value === "finish") return one ? complete(one) : bulk("complete", ids);
      if (hit.value === "open") return one && openDetail({ task: one });
      return bulkActions.delete(ids).then(() => ids.length > 1 && clearSelection());
    case "priority": return bulk("priority", ids, { priority: Number(hit.value) });
    case "points": return bulk("edit", ids, { fields: { points: Number(hit.value) } });
    case "project": return bulk("move", ids, { projectId: Number(hit.value) || null });
    case "field": case "pnav": return null;
    case "give": return give(tasks, hit.value === "anyone" ? "anyone" : Number(hit.value));
    case "day":
      if (hit.value === "none") return setDates(tasks, field, () => null);
      return setDates(tasks, field, (t) => dayFor(t, hit.value));
    case "clock": return setDates(tasks, field, (t) => whenFor(t, hit.value));
    case "nest": return nest(ids, hit.value);
    default: {
      const [kind, a, b] = hit.value.split(":");
      await place(kind, a, b, ids, d.index);
      if (ids.length > 1) clearSelection();
      return null;
    }
  }
}

/** A captured line dropped: points file it (with what else stuck); anything else asks for its points first. */
async function dropCapture(item, hit, field, stuck) {
  if (hit.kind === "act") {
    if (hit.value !== "delete") return null;
    await del(`/api/capture/${item.id}`);
    toast("Discarded");
    return changed();
  }
  if (hit.kind === "points") return fileCapture(item, Number(hit.value));
  const extra = freshPreset(hit, field);
  if (stuck != null) return fileCapture(item, stuck, extra);
  return setPoints(item, extra);
}

/** What a "+" dropped on `hit` starts the new task with. */
function freshPreset(hit, field) {
  switch (hit.kind) {
    case "priority": case "project": return presetFrom(hit.kind, hit.value);
    case "day": return hit.value === "none" ? {} : presetFrom("when", dayFor(null, hit.value), field);
    case "clock": return presetFrom("when", whenFor(null, hit.value), field);
    case "drop": return presetFrom("drop", hit.value, field);
    default: return {};
  }
}

/** Set the deadline or the planned time of each task. A deadline is never moved into the past. */
async function setDates(tasks, field, at) {
  await saveEach(tasks, (t) => {
    let d = at(t);
    if (d && field === "due" && d < new Date()) d = new Date(Date.now() + 3600000);
    return { [field]: d ? d.toISOString() : null };
  });
  await changed();
  const what = field === "due" ? "Deadline" : "Planned";
  const first = tasks.length === 1 ? at(tasks[0]) : null;
  toast(tasks.length > 1 ? `${tasks.length} tasks changed` : first ? `${what}: ${fmtDate(first, { weekday: "short", hour: "numeric", minute: "2-digit" })}` : `${what} cleared`);
  if (tasks.length > 1) clearSelection();
}

/** Give each task to `to` (a member's id or "anyone"). Each stays yours until it's accepted or claimed. */
async function give(tasks, to) {
  let done = 0;
  const failed = [];
  for (const t of tasks) {
    try { await giveTask(t, to, { quiet: tasks.length > 1 }); done++; } catch (err) { failed.push(`${t.title}: ${err.message}`); }
  }
  if (tasks.length > 1) toast(`${done} of ${tasks.length} given` + (failed.length ? `. Not given: ${failed.join("; ")}` : ""));
  else if (failed.length) toast(failed[0]);
  if (tasks.length > 1) clearSelection();
  await changed();
}

/** Put each task under `parentId`. The server refuses a loop or a tree too deep, and says why. */
async function nest(ids, parentId) {
  const r = await bulk("move", ids, { parentId });
  const no = r.results.find((x) => !x.ok);
  if (no) throw new Error(no.error);
  toast(ids.length === 1 ? "Now a sub-task" : `${ids.length} tasks are now sub-tasks`);
  if (ids.length > 1) clearSelection();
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
    // today, at a time already gone, would be overdue at once: the same path as "Move to today" (an hour from now)
    const late = a === dayKey(new Date()) ? due.map(taskOf).filter((t) => t && onDay(t.due, new Date(`${a}T00:00`)) < new Date()) : [];
    if (late.length) await reschedule(late, new Date());
    const rest = due.filter((id) => !late.some((t) => t.id === id));
    if (rest.length) await bulk("reschedule", rest, { date: a });
    if (planned.length) await bulk("reschedule", planned, { date: a, field: "scheduledAt" });
  }
}
