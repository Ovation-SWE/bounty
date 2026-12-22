// Upcoming: a week strip to jump with, then day by day. More days load as you reach the end.
// The first week shows every day; after that only days with something on them. Drag a task onto a day (or a day in
// the strip) to move it there; drag the + onto one to add a task for that day.

import { byDue, openTasks } from "../lib/store.js";
import { addDays, dayKey, fill, fmtDay, h, startOfDay } from "../lib/ui.js";
import { empty, section } from "./common.js";

const STEP = 21;

export default {
  title: () => "Upcoming",
  render(main) {
    const open = openTasks().filter((t) => t.due && !t.overdue).sort(byDue);
    const byDay = new Map();
    for (const t of open) {
      const k = dayKey(new Date(t.due));
      if (!byDay.has(k)) byDay.set(k, []);
      byDay.get(k).push(t);
    }
    const last = open.length ? startOfDay(new Date(open[open.length - 1].due)) : startOfDay(new Date());
    const today = startOfDay(new Date());

    const strip = h("div", { class: "week-strip", role: "group", "aria-label": "Jump to a day" },
      ...Array.from({ length: 7 }, (_, i) => {
        const d = addDays(today, i);
        const n = byDay.get(dayKey(d))?.length || 0;
        return h("button", { type: "button", class: i === 0 ? "on" : "", "aria-current": i === 0 ? "date" : null,
          "aria-label": `${fmtDay(d, { long: true })}, ${n ? `${n} task${n === 1 ? "" : "s"}` : "nothing due"}`, "data-drop": `day:${dayKey(d)}`,
          onclick: (e) => {
            for (const b of strip.children) b.classList.toggle("on", b === e.currentTarget);
            document.getElementById(`day-${dayKey(d)}`)?.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start" });
          } },
        h("span", { class: "wd" }, d.toLocaleDateString(undefined, { weekday: "narrow" })),
        h("span", { class: "dn" }, String(d.getDate())),
        h("span", { class: `dots${n ? "" : " none"}` }, n > 3 ? "•••" : "•".repeat(n)));
      }));

    const days = h("div", { class: "days-list" });
    const sentinel = h("div", { class: "sentinel" });
    let shown = 0;
    const more = () => {
      const until = shown + STEP;
      for (; shown < until; shown++) {
        const d = addDays(today, shown);
        if (d > last && shown >= 7) { sentinel.remove(); return; }
        const ts = byDay.get(dayKey(d)) || [];
        if (!ts.length && shown >= 7) continue;
        const title = shown < 7 ? `${fmtDay(d, { long: true })} · ${d.toLocaleDateString(undefined, { day: "numeric", month: "short" })}`
          : d.toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "short" });
        const s = section(title, ts, { when: "time", empty: "Nothing planned", cls: "day", drop: `day:${dayKey(d)}` });
        s.id = `day-${dayKey(d)}`;
        days.append(s);
      }
    };
    more();
    fill(main, strip, days, open.length ? sentinel : empty("Nothing scheduled ahead."));
    if (sentinel.isConnected) {
      const io = new IntersectionObserver((es) => { if (es.some((e) => e.isIntersecting)) more(); });
      io.observe(sentinel);
      return () => io.disconnect();
    }
  },
};
