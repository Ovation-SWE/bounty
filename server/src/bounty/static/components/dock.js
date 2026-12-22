// The drag dock: while a task is being dragged (it shrinks into a ball), a panel of drop targets opens beside the
// list (a desktop) or in the half of the screen away from your finger (a phone):
//
//   Finish · Open · Delete         what the task's own buttons do
//   1 2 3 5 8 … 50                 points (hover a moment and it sticks, then carry on to a day or project);
//                                  a captured line is filed as a task with them; your usual value is marked
//   P1 P2 P3 None                  priority
//   Deadline | Plan for            which date the days and the clock set (hover a moment to switch)
//   the next 8 days · No date      a day. Hover a moment and it sticks, then carry on to the clock for a time
//   the clock                      a time on that day: the angle is the time, inner ring AM, outer ring PM
//   Give to: Anyone · Sam · …      give it away: an offer to a person, or up for grabs (lib/people.js)
//   ‹ Inbox · projects ›           move it: a carousel of pages; hold the ball on ‹ or › to turn them
//
// dnd.js moves the ball and asks targetAt(x, y) what is under it; this module only draws and answers.

import { projectTree, state } from "../lib/store.js";
import { canGive, givable, givableNow } from "../lib/people.js";
import { dayKey, fmtTime, h, icon } from "../lib/ui.js";
import { PRIORITY_NAMES, POINT_STEPS, atTime, clockFace, onDay, timeAt } from "./pickers.js";

let dock = null, face = null;
export const dockState = { day: null, field: "due", points: null, capture: false }; // what stuck, and which date we set

export const dockOpen = () => Boolean(dock);

/** Open the dock for a drag that started at clientY `y` (it opens on the other half of a phone screen). */
export function openDock(tasks, y, { fresh = false, capture = false } = {}) {
  closeDock();
  dockState.day = null;
  dockState.field = "due";
  dockState.points = null;
  dockState.capture = capture;
  const one = tasks.length === 1 ? tasks[0] : null;
  const pad = (kind, value, label, extra = {}) => h("div", { class: `dock-pad ${extra.cls || ""}`, dataset: { dock: `${kind}:${value}` } },
    extra.ico ? icon(extra.ico, "ico sm") : null, extra.dot ? h("span", { class: `dot-color ${extra.dot}` }) : null, h("span", {}, label));
  const days = nextDays();
  face = clockFace();
  dock = h("div", { class: `dock ${y > innerHeight / 2 ? "at-top" : "at-bottom"}`, "aria-hidden": "true" },
    fresh ? h("div", { class: "dock-row acts" }, h("span", { class: "dock-cap" }, "New task: drop where it goes"))
    : capture ? h("div", { class: "dock-row acts" }, h("span", { class: "dock-cap" }, "Points make it a task"),
      pad("act", "delete", "Discard", { ico: "trash", cls: "bad" }))
    : h("div", { class: "dock-row acts" },
      one && one.status === "open" ? pad("act", "finish", "Finish", { ico: "check", cls: "good" }) : null,
      one ? pad("act", "open", "Open", { ico: "chevron" }) : null,
      pad("act", "delete", "Delete", { ico: "trash", cls: "bad" })),
    fresh ? null : pointsRow(one, pad),
    h("div", { class: "dock-row prio" }, [1, 2, 3, 4].map((p) => pad("priority", p, p === 4 ? "None" : `P${p}`, { ico: "flag", cls: `p${p}` }))),
    h("div", { class: "dock-row mode" }, pad("field", "due", "Deadline", { cls: "on" }), pad("field", "scheduledAt", "Plan for")),
    h("div", { class: "dock-row days" }, days.map(([k, top, num]) => h("div", { class: "dock-pad day", dataset: { dock: `day:${k}` } },
      h("span", { class: "dw" }, top), h("span", { class: "dn" }, num))),
    pad("day", "none", "No date", { cls: "ghosty day" })),
    h("div", { class: "dock-clock", dataset: { dock: "clock:" } }, face),
    fresh ? null : giveRow(tasks, pad),
    projectCarousel(pad));
  document.body.append(dock);
  requestAnimationFrame(() => dock?.classList.add("in"));
  return dock;
}

/** Points: the effort scale. The value the task has (or a captured line usually gets) is marked. */
function pointsRow(one, pad) {
  const mark = one ? (one.capture ? one.suggested?.points : one.points) : null;
  const steps = mark && !POINT_STEPS.includes(mark) ? [...POINT_STEPS, mark].sort((a, b) => a - b) : POINT_STEPS;
  return h("div", { class: "dock-row pts" }, steps.map((v) => pad("points", v, String(v), { cls: v === mark ? "suggested" : "" })));
}

/** Mark a points pad as the one that stuck. */
export function stickPoints(v) {
  dockState.points = v;
  for (const el of dock?.querySelectorAll("[data-dock^='points:']") || []) el.classList.toggle("armed", el.dataset.dock === `points:${v}`);
}

/** Right under the clock: who to give the task(s) to. Only when every dragged task can be given. */
function giveRow(tasks, pad) {
  if (!tasks.length || !tasks.every(canGive)) return null;
  const row = h("div", { class: "dock-row give" });
  const draw = (people) => row.replaceChildren(h("span", { class: "dock-cap" }, "Give to"),
    pad("give", "anyone", "Anyone", { ico: "points", cls: "anyone" }),
    ...people.map((p) => pad("give", p.id, p.name, { ico: "user" })));
  draw(givableNow());
  givable().then((ps) => { if (dock && row.isConnected) draw(ps); });
  return row;
}

/** Today and the next seven days (so the weekend and next week are always there): [key, word, day number]. */
function nextDays() {
  const now = new Date(), out = [];
  for (let i = 0; i < 8; i++) {
    const d = new Date(now.getFullYear(), now.getMonth(), now.getDate() + i);
    out.push([dayKey(d), i === 0 ? "Today" : i === 1 ? "Tmrw" : d.toLocaleDateString(undefined, { weekday: "short" }), String(d.getDate())]);
  }
  return out;
}

// --- projects: a carousel, so any number of them fit. Hover the ‹ or › edge and the pages turn. ---------------

const PER_PAGE = 6;
let carousel = null;

function projectCarousel(pad) {
  const items = [{ id: 0, name: "Inbox", ico: "inbox" },
    ...projectTree().map(({ project: p, depth }) => ({ id: p.id, name: `${depth ? "› " : ""}${p.name}`, dot: p.color ? `c-${p.color}` : "" }))];
  const pages = Math.max(1, Math.ceil(items.length / PER_PAGE));
  const grid = h("div", { class: "proj-page" });
  const dots = h("div", { class: "proj-dots" });
  const edge = (dir) => h("div", { class: `dock-pad proj-edge${pages > 1 ? "" : " off"}`, dataset: { dock: `pnav:${dir}` } }, dir < 0 ? "‹" : "›");
  carousel = { page: 0, pages, draw(dir = 0) {
    const from = this.page * PER_PAGE;
    grid.replaceChildren(...items.slice(from, from + PER_PAGE).map((it) => pad("project", it.id, it.name, { ico: it.ico, dot: it.dot })));
    grid.classList.remove("from-left", "from-right");
    if (dir) { void grid.offsetWidth; grid.classList.add(dir > 0 ? "from-right" : "from-left"); }
    dots.replaceChildren(...(pages > 1 ? Array.from({ length: pages }, (_, i) => h("span", { class: i === this.page ? "on" : "" })) : []));
  } };
  carousel.draw();
  return h("div", { class: "dock-projects" }, edge(-1), h("div", { class: "proj-view" }, grid, dots), edge(1));
}

/** Turn the project pages one step (wrapping around). */
export function flipProjects(dir) {
  if (!carousel || carousel.pages < 2) return;
  carousel.page = (carousel.page + dir + carousel.pages) % carousel.pages;
  carousel.draw(dir);
}

export function closeDock() {
  carousel = null;
  dock?.remove();
  dock = null; face = null;
}

/** Mark a day pad as the one that stuck (or none). */
export function stickDay(key) {
  dockState.day = key;
  for (const el of dock?.querySelectorAll("[data-dock^='day:']") || []) el.classList.toggle("armed", el.dataset.dock === `day:${key}`);
}

export function setField(f) {
  dockState.field = f;
  for (const el of dock?.querySelectorAll("[data-dock^='field:']") || []) el.classList.toggle("on", el.dataset.dock === `field:${f}`);
}

/**
 * What is under (x, y) in the dock: {kind, value, el, label} or null. For the clock, value is {hh, mm} and the
 * label says the time it would set (on the day that stuck, if any).
 */
export function targetAt(x, y, task) {
  if (!dock) return null;
  const el = document.elementFromPoint(x, y)?.closest?.("[data-dock]");
  if (!el || !dock.contains(el)) { face?.hand(null); return null; }
  const [kind, raw] = el.dataset.dock.split(/:(.*)/s);
  if (kind === "clock") {
    const t = timeAt(face, x, y);
    face.hand(t);
    if (!t) return null;
    const when = whenFor(task, t);
    return { kind, value: t, el, label: `${dayWord(when)} ${fmtTime(when)}` };
  }
  face?.hand(null);
  const label = {
    act: { finish: "Finish it", open: "Open it", delete: dockState.capture ? "Discard it" : "Delete it" }[raw],
    points: dockState.capture ? `Make it a task for ${raw} pts (hold, then a day or project)` : `${raw} points`,
    priority: PRIORITY_NAMES[raw],
    field: raw === "due" ? "Set the deadline" : "Set the planned day",
    day: raw === "none" ? (dockState.field === "due" ? "No deadline" : "Not planned") : dayLabel(raw),
    pnav: carousel?.pages > 1 ? `More projects (${carousel.page + 1} of ${carousel.pages}): hold here` : "That's all the projects",
    project: raw === "0" ? "Move to Inbox" : `Move to ${state.structure.projects.find((p) => p.id === Number(raw))?.name || "project"}`,
    give: raw === "anyone" ? "Put it up for grabs: the first to claim it gets it"
      : `Offer it to ${givableNow().find((p) => String(p.id) === raw)?.name || "them"}: they accept or not`,
  }[kind];
  return { kind, value: raw, el, label };
}

/** The date-time a clock drop sets: that time on the day that stuck, else on the task's own day. */
export function whenFor(task, { hh, mm }) {
  const iso = task?.[dockState.field] || null;
  return atTime(iso, hh, mm, dockState.day ? new Date(`${dockState.day}T00:00`) : null);
}

/** The date-time a day drop sets: that day, at the task's own time (6pm if it had none). */
export const dayFor = (task, key) => onDay(task?.[dockState.field] || null, new Date(`${key}T00:00`));

const dayLabel = (key) => new Date(`${key}T00:00`).toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" });
const dayWord = (d) => {
  const diff = Math.round((new Date(d.getFullYear(), d.getMonth(), d.getDate()) - new Date(new Date().toDateString())) / 86400000);
  return diff === 0 ? "Today" : diff === 1 ? "Tomorrow" : d.toLocaleDateString(undefined, { weekday: "short", day: "numeric" });
};
