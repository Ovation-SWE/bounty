// Today: what's overdue (with a one-tap "move to today"), what's due today by time, and what needs you.

import { reschedule } from "../lib/actions.js";
import { byDue, isMine, openTasks, state } from "../lib/store.js";
import { ask, dayDiff, fill, h, run } from "../lib/ui.js";
import { empty, linkRow, section } from "./common.js";
import { avoidanceCard } from "../components/avoidance.js";
import { todayGoal } from "./insights.js";

export default {
  title: () => "Today",
  render(main) {
    const open = openTasks().sort(byDue);
    const overdue = open.filter((t) => t.overdue);
    const today = open.filter((t) => !t.overdue && t.due && dayDiff(new Date(t.due)) <= 0);
    const c = state.summary?.counts || {};
    const undated = open.filter((t) => !t.due).length;
    const focusIds = state.summary?.weekFocus?.taskIds || [];
    const focus = focusIds.map((id) => open.find((t) => t.id === id)).filter(Boolean);

    const moveAll = overdue.length > 1 && isMine()
      ? h("button", { type: "button", class: "ghost small", onclick: run(async () => {
        if (!(await ask({ title: `Move ${overdue.length} overdue tasks to today?`,
          body: state.hasPartner ? "Moving a penalised task later goes to your reviewer to approve." : "",
          ok: "Move" }))) return;
        await reschedule(overdue, new Date());
      }) }, "Move all to today") : null;

    const date = new Date().toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" });
    fill(main, 
      h("div", { class: "today-head" }, h("p", { class: "subtitle muted" }, date), todayGoal()),
      c.needsYou ? linkRow("#needs", c.needsYou === 1 ? "1 thing needs you" : `${c.needsYou} things need you`,
        { ico: "bell", cls: "attention" }) : null,
      focus.length ? section("This week", focus, { actions: h("a", { href: "#plan", class: "small" }, "Plan") }) : null,
      isMine() ? avoidanceCard() : null,
      section("Overdue", overdue, { actions: moveAll, cls: "overdue" }),
      overdue.length && isMine() ? h("p", { class: "muted small" }, "It happens. Open one to re-plan it, or make it smaller.") : null,
      section(overdue.length ? "Today" : null, today, { when: "time" }),
      !overdue.length && !today.length
        ? empty(isMine() ? "Nothing due today. Press + to add a task." : "Nothing due today.") : null,
      h("div", { class: "links" },
        undated ? linkRow("#anytime", "No date", { ico: "browse", count: undated }) : null,
        isMine() ? linkRow("#plan", "Plan the week", { ico: "upcoming" }) : null,
        linkRow("#finished", "Finished", { ico: "check", count: c.doneToday ? `${c.doneToday} today` : null })));
  },
};
