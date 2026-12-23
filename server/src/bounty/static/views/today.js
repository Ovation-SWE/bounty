// Today: what's overdue (with a one-tap "move to today"), what's due today by time, and what needs you.

import { reschedule } from "../lib/actions.js";
import { byDue, openTasks, state } from "../lib/store.js";
import { dayDiff, dayKey, fill, fmtDate, h, run } from "../lib/ui.js";
import { empty, linkRow, section } from "./common.js";
import { avoidanceCard } from "../components/avoidance.js";
import { todayGoal } from "../components/goal.js";
import { guideCard } from "../components/guideCard.js";
import { gestureCard } from "../components/gestures.js";

export default {
  local: true, // drawn from the state alone (lib/store.js): redrawn at once for a change of this device's
  title: () => "Today",
  render(main) {
    const open = openTasks().sort(byDue);
    const overdue = open.filter((t) => t.overdue);
    const today = open.filter((t) => !t.overdue && t.due && dayDiff(new Date(t.due)) <= 0);
    const c = state.summary?.counts || {};
    const undated = open.filter((t) => !t.due).length;
    const focusIds = state.summary?.weekFocus?.taskIds || [];
    const focus = focusIds.map((id) => open.find((t) => t.id === id)).filter(Boolean);

    const moveAll = overdue.length > 1
      ? h("button", { type: "button", class: "ghost small", onclick: run(async () => {
        await reschedule(overdue, new Date());
      }) }, "Move all to today") : null;

    const date = fmtDate(new Date(), { weekday: "long", day: "numeric", month: "long" });
    fill(main, 
      h("div", { class: "today-head" }, h("p", { class: "subtitle muted" }, date), todayGoal()),
      c.needsYou ? linkRow("#needs", c.needsYou === 1 ? "1 thing needs you" : `${c.needsYou} things need you`,
        { ico: "bell", cls: "attention" }) : null,
      focus.length ? section("This week", focus, { actions: h("a", { href: "#plan", class: "small" }, "Plan") }) : null,
      guideCard() || gestureCard(overdue.length + today.length > 0),
      avoidanceCard(),
      section("Overdue", overdue, { actions: moveAll, cls: "overdue" }),
      overdue.length ? h("p", { class: "muted small" }, "It happens. Open one to re-plan it, or make it smaller.") : null,
      section(overdue.length || !today.length ? "Today" : null, today, { when: "time", drop: `day:${dayKey(new Date())}`,
        empty: overdue.length ? "Drop an overdue task here to do it today." : "Nothing due today. Press + to add a task, or drag the + here." }),
      h("div", { class: "links" },
        undated ? linkRow("#anytime", "No date", { ico: "browse", count: undated }) : null,
        linkRow("#plan", "Plan the week", { ico: "upcoming" }),
        linkRow("#finished", "Finished", { ico: "check", count: c.doneToday ? `${c.doneToday} today` : null })));
  },
};
