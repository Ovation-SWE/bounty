// Goals at a glance: the progress ring, Today's small goal line and the goal card. Apart from views/insights.js so
// that Today and Habits don't load every chart. The SVG and date helpers here are what the charts use too.

import { link } from "../lib/router.js";
import { state } from "../lib/store.js";
import { fmtDate, h } from "../lib/ui.js";

const NS = "http://www.w3.org/2000/svg";
export function s(tag, attrs = {}, ...kids) {
  const el = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) if (v != null && v !== false) el.setAttribute(k, v);
  for (const kid of kids.flat()) if (kid != null && kid !== false) el.append(kid);
  return el;
}
export const tip = (text) => s("title", {}, text); // the browser's hover tooltip on a mark (text only)

const asDate = (iso) => { const [y, m, d] = iso.split("-").map(Number); return new Date(y, m - 1, d); };
export const short = (iso) => fmtDate(asDate(iso), { day: "numeric", month: "short" });
export const weekday = (iso) => fmtDate(asDate(iso), { weekday: "short" });
export const plural = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

/** A progress ring: done of goal (a goal of 0 is off). */
export function ring(done, goal, { size = 44, label = null, off = false } = {}) {
  const r = size / 2 - 4, c = 2 * Math.PI * r;
  const frac = goal ? Math.min(1, done / goal) : 0;
  const text = label || (goal ? `${done} of ${goal} tasks today` : `${done} done today`);
  return s("svg", { viewBox: `0 0 ${size} ${size}`, width: size, height: size, class: `ring${frac >= 1 ? " met" : ""}${off ? " off" : ""}`, role: "img", "aria-label": text },
    tip(text),
    s("circle", { cx: size / 2, cy: size / 2, r, class: "track" }),
    s("circle", { cx: size / 2, cy: size / 2, r, class: "fill", "stroke-dasharray": `${(frac * c).toFixed(2)} ${c.toFixed(2)}`,
      transform: `rotate(-90 ${size / 2} ${size / 2})` }),
    s("text", { x: size / 2, y: size / 2 + 4, "text-anchor": "middle", class: "ring-text" }, String(done)));
}

/** Today: a small ring with today's goal, from the summary (no extra call). */
export function todayGoal() {
  const g = state.summary?.goal;
  if (!g || (!g.daily && !g.weekly)) return null;
  const text = g.daily ? `${g.doneToday} of ${g.daily} today` : `${g.doneToday} done today`;
  return h("a", { href: "#insights", class: "goal-mini", "aria-label": `Daily goal: ${text}${g.dayOff ? " (day off)" : ""}. Open insights.` },
    ring(g.doneToday, g.daily, { size: 32, label: text, off: g.dayOff }),
    h("span", {}, h("strong", {}, text), g.dayOff ? h("span", { class: "muted" }, " · day off")
      : g.weekly ? h("span", { class: "muted" }, ` · ${g.doneWeek} of ${g.weekly} this week`) : null));
}

/** Goal progress and streaks (Insights and Habits). */
export function goalCard(g) {
  const d = g.daily, w = g.weekly;
  const streak = (x, unit) => h("span", {}, h("strong", {}, plural(x.current, unit)), h("span", { class: "muted" }, ` streak · best ${x.longest}`));
  return h("section", { class: "card goal-card", "aria-label": "Goals" },
    h("div", { class: "goal-row" },
      ring(d.done, d.goal, { size: 56, off: d.dayOff, label: d.goal ? `${d.done} of ${d.goal} tasks today` : `${d.done} done today, no daily goal` }),
      h("div", { class: "grow" },
        h("h3", {}, d.goal ? `${d.done} of ${d.goal} today` : `${d.done} done today`,
          d.dayOff ? h("span", { class: "muted small" }, " · day off") : d.met ? h("span", { class: "tone-good small" }, " · goal met") : null),
        d.goal ? streak(d, "day") : h("span", { class: "muted small" }, "No daily goal")),
      w.goal ? h("div", { class: "goal-week" },
        h("h3", {}, `${w.done} of ${w.goal}`), h("span", { class: "muted small" }, "this week"), h("br"), streak(w, "week")) : null),
    h("ol", { class: "week-dots", "aria-label": "The last 7 days" }, g.last7.map((x) => h("li", {
      class: x.off ? "off" : x.met ? "met" : x.done ? "some" : "", title: `${weekday(x.date)}: ${plural(x.done, "task")}${x.off ? ", day off" : x.met ? ", goal met" : ""}` },
    h("span", { class: "wd" }, weekday(x.date)), h("span", { class: "n" }, x.off ? "–" : String(x.done))))),
    h("a", { href: link("settings", "goals"), class: "muted small" }, "Goals and days off"));
}
