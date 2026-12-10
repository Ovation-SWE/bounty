// Layouts for a project or a filter: list (the views draw it), board (columns) and calendar (month or week).
// The choice is saved on the server per project / saved filter. A board scrolls sideways inside itself, never
// the page. Columns and days are drop targets (see lib/dnd.js); with the keyboard, m moves the focused task (or the
// selection) to another project or section and d reschedules it, on a board row or a calendar chip alike (app.js).

import { addDays, dayKey, fill, fmtTime, h, icon, startOfDay } from "../lib/ui.js";
import { empty, section, taskTree } from "../views/common.js";
import { openDetail } from "./detail.js";

export const LAYOUTS = [["list", "List", "list"], ["board", "Board", "board"], ["calendar", "Calendar", "upcoming"]];

/** List / Board / Calendar buttons. */
export function layoutSwitch(current, onPick) {
  return h("div", { class: "seg", role: "group", "aria-label": "Layout" }, LAYOUTS.map(([v, label, ic]) =>
    h("button", { type: "button", class: `ghost small${v === current ? " on" : ""}`, "aria-pressed": String(v === current),
      title: label, onclick: () => v !== current && onPick(v) }, icon(ic, "ico sm"), h("span", { class: "seg-l" }, label))));
}

/** Columns: [{title, tasks, drop?, cls?, actions?}]. */
export function board(columns, { order = null } = {}) {
  return h("div", { class: "board layout-wide", role: "list" }, columns.map((c) =>
    h("div", { class: `board-col ${c.cls || ""}`, role: "listitem", "data-drop": c.drop || null, "aria-label": c.title },
      h("div", { class: "group-head" }, h("h2", {}, c.title), h("span", { class: "count" }, c.tasks.length || ""),
        h("span", { class: "spacer" }), c.actions || null),
      c.tasks.length ? h("ul", { class: "tasks" }, taskTree(c.tasks, { order, project: c.project ?? true }))
        : h("ul", { class: "tasks" }, h("li", { class: "empty small" }, "Drop tasks here, or press m on a task")))));
}

// --- calendar ----------------------------------------------------------------------------------------------

const views = new Map(); // per project / filter: {mode, anchor, day}
const WEEK = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const monday = (d) => { const s = startOfDay(d); return addDays(s, -((s.getDay() + 6) % 7)); };

/** When a task sits on the calendar: its planned time if it has one, else its due time. */
export const calWhen = (t) => t.scheduledAt || t.due;

/** A month or week grid of `tasks`; tap a day to list it below. `key` keeps the place per project or filter. */
export function calendar(tasks, key) {
  const st = views.get(key) || { mode: "month", anchor: startOfDay(new Date()), day: dayKey(new Date()) };
  views.set(key, st);
  const wrap = h("div", { class: "calendar layout-wide" });
  const byDay = new Map();
  for (const t of tasks) {
    const w = calWhen(t);
    if (!w) continue;
    const k = dayKey(new Date(w));
    if (!byDay.has(k)) byDay.set(k, []);
    byDay.get(k).push(t);
  }
  for (const ts of byDay.values()) ts.sort((a, b) => calWhen(a).localeCompare(calWhen(b)));
  const undated = tasks.filter((t) => !calWhen(t));

  const draw = () => {
    const first = st.mode === "month" ? monday(new Date(st.anchor.getFullYear(), st.anchor.getMonth(), 1)) : monday(st.anchor);
    const n = st.mode === "month" ? 42 : 7;
    const today = dayKey(new Date());
    const title = st.mode === "month" ? st.anchor.toLocaleDateString(undefined, { month: "long", year: "numeric" })
      : `${first.toLocaleDateString(undefined, { day: "numeric", month: "short" })} – ${addDays(first, 6).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" })}`;
    const step = (k) => () => {
      st.anchor = st.mode === "month" ? new Date(st.anchor.getFullYear(), st.anchor.getMonth() + k, 1) : addDays(st.anchor, 7 * k);
      draw();
    };
    const cells = Array.from({ length: n }, (_, i) => {
      const d = addDays(first, i);
      const k = dayKey(d);
      const ts = byDay.get(k) || [];
      const out = st.mode === "month" && d.getMonth() !== st.anchor.getMonth();
      return h("div", { class: `cal-day${out ? " out" : ""}${k === today ? " today" : ""}${k === st.day ? " on" : ""}`,
        "data-drop": `day:${k}` },
        h("button", { type: "button", class: "cal-num", "aria-label": `${d.toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" })}, ${ts.length} task${ts.length === 1 ? "" : "s"}`,
          "aria-pressed": String(k === st.day), "aria-current": k === today ? "date" : null,
          onclick: () => { st.day = k; draw(); } }, String(d.getDate()), ts.length ? h("span", { class: "cal-dot", "aria-hidden": "true" }, String(ts.length)) : null),
        h("div", { class: "cal-chips" }, ts.slice(0, st.mode === "month" ? 3 : 50).map((t) => h("button", {
          type: "button", class: `cal-chip${t.overdue ? " late" : ""}${t.priority < 4 ? ` p${t.priority}` : ""}`, dataset: { id: t.id },
          title: t.title, onclick: () => openDetail({ task: t }) },
          calWhen(t) && st.mode === "week" ? h("span", { class: "muted" }, `${fmtTime(new Date(calWhen(t)))} `) : null, t.title)),
          ts.length > 3 && st.mode === "month" ? h("button", { type: "button", class: "cal-more", onclick: () => { st.day = k; draw(); } }, `+${ts.length - 3}`) : null));
    });
    const picked = byDay.get(st.day) || [];
    const pickedDate = new Date(`${st.day}T12:00:00`);
    fill(wrap,
      h("div", { class: "cal-bar" },
        h("button", { type: "button", class: "icon-btn", "aria-label": "Earlier", onclick: step(-1) }, icon("back")),
        h("h2", { class: "cal-title" }, title),
        h("button", { type: "button", class: "icon-btn", "aria-label": "Later", onclick: step(1) }, icon("chevron")),
        h("span", { class: "spacer" }),
        h("button", { type: "button", class: "ghost small", onclick: () => { st.anchor = startOfDay(new Date()); st.day = dayKey(new Date()); draw(); } }, "Today"),
        h("div", { class: "seg", role: "group", "aria-label": "Calendar range" }, [["month", "Month"], ["week", "Week"]].map(([m, l]) =>
          h("button", { type: "button", class: `ghost small${st.mode === m ? " on" : ""}`, "aria-pressed": String(st.mode === m),
            onclick: () => { st.mode = m; if (m === "week") st.anchor = new Date(`${st.day}T12:00:00`); draw(); } }, l)))),
      // A plain grid of day buttons (each names its own weekday and count), not an ARIA grid: Tab walks the days.
      h("div", { class: `cal-grid ${st.mode}`, role: "group", "aria-label": title },
        WEEK.map((w) => h("div", { class: "cal-wd", "aria-hidden": "true" }, w)), cells),
      section(pickedDate.toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" }), picked,
        { when: "time", empty: "Nothing on this day. Drag a task onto a day to move it there.", cls: "cal-list" }),
      undated.length ? section("No date", undated, { cls: "cal-list" }) : null,
      !tasks.length ? empty("Nothing to show.") : null);
  };
  draw();
  return wrap;
}
