// Insights (#insights: yours, or a reviewed member's; #insights/<project>: one project), the goal card shown here
// and in Habits, the small goal ring on Today, and the Goals and days off settings page.
// Charts are inline SVG made with createElementNS; every chart has a title, a description and a table.

import { del, get, patch, post } from "../lib/api.js";
import { go, link } from "../lib/router.js";
import { isMine, projectByName, state } from "../lib/store.js";
import { ask, fill, fmtPts, h, run, toast } from "../lib/ui.js";
import { empty } from "./common.js";

const NS = "http://www.w3.org/2000/svg";
function s(tag, attrs = {}, ...kids) {
  const el = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) if (v != null && v !== false) el.setAttribute(k, v);
  for (const kid of kids.flat()) if (kid != null && kid !== false) el.append(kid);
  return el;
}
const tip = (text) => s("title", {}, text); // the browser's hover tooltip on a mark (text only)

const asDate = (iso) => { const [y, m, d] = iso.split("-").map(Number); return new Date(y, m - 1, d); };
const short = (iso) => asDate(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" });
const weekday = (iso) => asDate(iso).toLocaleDateString(undefined, { weekday: "short" });
const plural = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

let chartSeq = 0;
/** A figure: the SVG (role=img, labelled by its title and description) and the same numbers as a table. */
function figure(title, desc, svg, head, rows) {
  const id = `chart${++chartSeq}`;
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-labelledby", `${id}t ${id}d`);
  svg.prepend(s("title", { id: `${id}t` }, title), s("desc", { id: `${id}d` }, desc));
  return h("figure", { class: "chart" },
    h("figcaption", {}, title), svg,
    h("details", {}, h("summary", { class: "muted small" }, "Show as a table"),
      h("table", { class: "chart-table" }, h("thead", {}, h("tr", {}, head.map((x) => h("th", { scope: "col" }, x)))),
        h("tbody", {}, rows.map((r) => h("tr", {}, r.map((c, i) => (i ? h("td", {}, String(c)) : h("th", { scope: "row" }, String(c))))))))));
}

const W = 320, PAD = 18;
/** Bars from a zero baseline. items: [{label, value, tip}]. Up to two series: `down` values go below the line. */
function bars(items, { height = 110, down = null, labelEvery = null } = {}) {
  const n = items.length;
  const top = Math.max(1, ...items.map((x) => x.value), ...(down ? items.map((x) => x.down) : []));
  const plotH = height - PAD - (down ? 0 : 4);
  const base = down ? PAD + plotH / 2 : PAD + plotH;
  const scale = (down ? plotH / 2 - 2 : plotH - 2) / top;
  const slot = (W - 8) / n, bw = Math.max(2, slot - 2);
  const svg = s("svg", { viewBox: `0 0 ${W} ${height + 16}`, class: "chart-svg" });
  svg.append(s("text", { x: 2, y: 11, class: "axis" }, `max ${fmtPts(top)}`),
    s("line", { x1: 0, x2: W, y1: base, y2: base, class: "baseline" }));
  const every = labelEvery || Math.ceil(n / 7);
  items.forEach((x, i) => {
    const cx = 4 + i * slot;
    const g = s("g", { class: "mark" }, tip(x.tip));
    g.append(s("rect", { x: cx, y: PAD - 4, width: slot, height: height - PAD + 4, class: "hit" }));
    if (x.value > 0) {
      const bh = Math.max(1.5, x.value * scale);
      g.append(s("rect", { x: cx + 1, y: base - bh, width: bw, height: bh, rx: Math.min(2, bw / 2), class: down ? "bar earn" : `bar${x.cls ? ` ${x.cls}` : ""}` }));
    }
    if (down && x.down > 0) {
      const bh = Math.max(1.5, x.down * scale);
      g.append(s("rect", { x: cx + 1, y: base + 1, width: bw, height: bh, rx: Math.min(2, bw / 2), class: "bar spend" }));
    }
    if ((n - 1 - i) % every === 0) g.append(s("text", { x: cx + slot / 2, y: height + 12, class: "axis", "text-anchor": "middle" }, x.label));
    svg.append(g);
  });
  return svg;
}

/** A line over days (the burn-down). */
function line(items, { height = 110 } = {}) {
  const n = items.length;
  const top = Math.max(1, ...items.map((x) => x.value));
  const y = (v) => PAD + (height - PAD - 4) * (1 - v / top);
  const x = (i) => 4 + (i * (W - 8)) / Math.max(1, n - 1);
  const svg = s("svg", { viewBox: `0 0 ${W} ${height + 16}`, class: "chart-svg" });
  svg.append(s("text", { x: 2, y: 11, class: "axis" }, `max ${top}`),
    s("line", { x1: 0, x2: W, y1: height - 4, y2: height - 4, class: "baseline" }),
    s("polyline", { points: items.map((p, i) => `${x(i).toFixed(1)},${y(p.value).toFixed(1)}`).join(" "), class: "trend" }));
  const every = Math.ceil(n / 6);
  items.forEach((p, i) => {
    const g = s("g", { class: "mark" }, tip(p.tip),
      s("rect", { x: x(i) - (W / n) / 2, y: 0, width: W / n, height, class: "hit" }),
      s("circle", { cx: x(i), cy: y(p.value), r: 3, class: "point" }));
    if ((n - 1 - i) % every === 0) g.append(s("text", { x: Math.min(W - 16, Math.max(16, x(i))), y: height + 12, class: "axis", "text-anchor": "middle" }, p.label));
    svg.append(g);
  });
  return svg;
}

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
    isMine() ? h("a", { href: link("settings", "goals"), class: "muted small" }, "Goals and days off") : null);
}

const DAYS_KEY = "bountyInsightDays";
export default {
  title: (arg) => (arg ? `${arg}: insights` : "Insights"),
  back: (arg) => (arg ? link("project", arg) : "#browse"),
  async render(main, arg) {
    if (arg) return projectInsights(main, arg);
    let days = 7;
    try { days = Number(localStorage.getItem(DAYS_KEY)) || 7; } catch { /* fine */ }
    const r = await get("/api/insights", { days });
    const t = r.totals;
    const seg = h("div", { class: "seg", role: "radiogroup", "aria-label": "Range" }, [7, 30].map((n) =>
      h("button", { type: "button", role: "radio", "aria-checked": String(n === days), class: n === days ? "on" : "",
        onclick: () => { try { localStorage.setItem(DAYS_KEY, String(n)); } catch { /* fine */ } go("insights", null, { replace: true }); } }, `${n} days`)));
    const stat = (n, label, cls = "") => h("div", { class: `stat ${cls}` }, h("strong", {}, String(n)), h("span", {}, label));
    const perDay = r.daily.map((x) => ({ label: days > 7 ? short(x.date) : weekday(x.date), value: x.completed,
      tip: `${short(x.date)}: ${plural(x.completed, "task")}` }));
    const perWeek = r.weekly.map((x) => ({ label: short(x.week), value: x.completed, tip: `Week of ${short(x.week)}: ${plural(x.completed, "task")}` }));
    const money = r.daily.map((x) => ({ label: days > 7 ? short(x.date) : weekday(x.date), value: x.earned, down: x.spent,
      tip: `${short(x.date)}: +${fmtPts(x.earned)} earned, -${fmtPts(x.spent)} spent` }));
    fill(main,
      h("div", { class: "row wrap insights-head" }, seg, h("span", { class: "spacer" })),
      goalCard(r.goals),
      h("div", { class: "stats" },
        stat(t.completed, "completed"), stat(t.onTime, "on time", "good"), stat(t.late, "late", "warn"),
        stat(t.missed, "missed", "bad")),
      h("div", { class: "charts" },
        figure(`Tasks completed, last ${days} days`, `Completed tasks per day, ${r.daily[0].date} to ${r.today}. ${t.completed} in all.`,
          bars(perDay), ["Day", "Completed"], r.daily.map((x) => [x.date, x.completed])),
        figure("Tasks completed, last 12 weeks", "Completed tasks per week, Monday to Sunday.",
          bars(perWeek, { labelEvery: 3 }), ["Week of", "Completed"], r.weekly.map((x) => [x.week, x.completed])),
        h("div", {}, figure(`Points earned and spent, last ${days} days`,
          `Earned above the line, spent below. +${fmtPts(t.earned)} earned, -${fmtPts(t.spent)} spent, -${fmtPts(t.penalties)} in penalties.`,
          bars(money, { height: 130, down: true }), ["Day", "Earned", "Spent", "Penalties"],
          r.daily.map((x) => [x.date, fmtPts(x.earned), fmtPts(x.spent), fmtPts(x.penalties)])),
        h("p", { class: "legend small" }, h("span", { class: "key earn" }), "Earned ", h("span", { class: "key spend" }), "Spent",
          h("span", { class: "muted" }, ` · penalties -${fmtPts(t.penalties)}`)))),
      r.byProject.length ? h("section", { class: "card" }, h("h3", {}, "Completed by project"),
        h("ul", { class: "plain by-project" }, r.byProject.map((p) => h("li", {},
          p.id ? h("a", { href: link("insights", p.name), class: "grow" }, p.name) : h("span", { class: "grow" }, p.name),
          h("meter", { min: "0", max: String(r.byProject[0].completed), value: String(p.completed), "aria-label": `${p.name}: ${p.completed}` }),
          h("span", { class: "num" }, String(p.completed)))))) : null);
  },
};

async function projectInsights(main, name) {
  const p = projectByName(name);
  if (!p) { fill(main, empty("No such project.")); return; }
  let subs = true;
  try { subs = localStorage.getItem("bountyInsightSubs") !== "0"; } catch { /* fine */ }
  const r = await get(`/api/insights/projects/${p.id}`, { subprojects: subs });
  const hasKids = state.structure.projects.some((x) => x.parentId === p.id);
  const pct = Math.round(r.progress * 100);
  fill(main,
    h("section", { class: "card goal-row" },
      ring(r.completed, r.completed + r.open, { size: 56, label: `${pct}% done: ${r.completed} completed, ${r.open} open` }),
      h("div", { class: "grow" }, h("h3", {}, `${pct}% done`),
        h("span", { class: "muted" }, `${r.completed} completed · ${r.open} open`),
        r.overdue ? h("span", { class: "tone-bad" }, ` · ${r.overdue} overdue`) : null),
      hasKids ? h("label", { class: "checkline small" }, h("input", { type: "checkbox", checked: subs, onchange: (e) => {
        try { localStorage.setItem("bountyInsightSubs", e.target.checked ? "1" : "0"); } catch { /* fine */ }
        projectInsights(main, name).catch((err) => toast(err.message));
      } }), " Sub-projects") : null),
    h("div", { class: "charts" },
      figure("Open tasks, last 28 days", `Tasks still open at the end of each day. ${r.burndown[0].remaining} then, ${r.burndown.at(-1).remaining} now.`,
        line(r.burndown.map((x) => ({ label: short(x.date), value: x.remaining, tip: `${short(x.date)}: ${x.remaining} open, ${x.completed} completed` }))),
        ["Day", "Open", "Completed"], r.burndown.map((x) => [x.date, x.remaining, x.completed])),
      figure("Completed per week, last 8 weeks", "Completed tasks in this project per week.",
        bars(r.weekly.map((x) => ({ label: short(x.week), value: x.completed, tip: `Week of ${short(x.week)}: ${plural(x.completed, "task")}` })), { labelEvery: 2 }),
        ["Week of", "Completed"], r.weekly.map((x) => [x.week, x.completed]))),
    r.children.length ? h("section", { class: "card" }, h("h3", {}, "Sub-projects"),
      h("ul", { class: "plain by-project" }, r.children.map((c) => h("li", {},
        h("a", { href: link("insights", c.name), class: "grow" }, c.name),
        h("meter", { min: "0", max: "1", value: String(c.progress), "aria-label": `${c.name}: ${Math.round(c.progress * 100)}% done` }),
        h("span", { class: "num" }, `${Math.round(c.progress * 100)}%`))))) : null,
    h("section", { class: "card" }, h("h3", {}, "Recent activity"),
      r.activity.length ? h("ul", { class: "plain" }, r.activity.map((e) => h("li", { class: "small" },
        h("span", { class: "muted" }, `${short(e.at.slice(0, 10))} `), `${e.actor || "Bounty"} ${e.kind.replace("_", " ")} `,
        h("strong", {}, e.data.title || ""))))
        : h("p", { class: "muted" }, "Nothing yet.")));
}

// --- settings: goals and days off ----------------------------------------------------------------------

const WD = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];
const wdName = (d) => new Date(2024, 0, 1 + WD.indexOf(d)).toLocaleDateString(undefined, { weekday: "short" }); // 1 Jan 2024: a Monday

export async function goalsPage(el) {
  const g = (await get("/api/goals", { member: null })).settings;
  const num = (name, value, label) => h("label", { class: "field" }, h("span", {}, label),
    h("input", { name, type: "number", min: "0", max: name === "daily" ? "1000" : "7000", value: String(value), inputmode: "numeric" }));
  const notify = h("input", { type: "checkbox", name: "notify", checked: g.notify });
  const f = h("form", { class: "card fields" }, h("h3", { class: "wide" }, "Goals"),
    h("p", { class: "muted small wide" }, "Tasks to complete each day and each week (Monday to Sunday). 0 turns a goal off. Meeting them builds goal streaks."),
    num("daily", g.daily, "Tasks a day"), num("weekly", g.weekly, "Tasks a week"),
    h("label", { class: "checkline wide" }, notify, " Notify me when I reach my daily goal"),
    h("div", { class: "row wide" }, h("button", { class: "primary" }, "Save")));
  f.addEventListener("submit", run(async () => {
    const d = new FormData(f);
    await patch("/api/goals", { daily: Number(d.get("daily") || 0), weekly: Number(d.get("weekly") || 0), notify: notify.checked });
    toast("Saved");
  }));

  const days = h("div", { class: "seg wrap", role: "group", "aria-label": "Days off" }, WD.map((d) =>
    h("button", { type: "button", "aria-pressed": String(g.daysOff.includes(d)), class: g.daysOff.includes(d) ? "on" : "",
      onclick: run(async () => {
        const next = g.daysOff.includes(d) ? g.daysOff.filter((x) => x !== d) : [...g.daysOff, d];
        await patch("/api/goals", { daysOff: next });
        await goalsPage(el);
      }) }, wdName(d))));
  const vac = g.vacations.map((v) => h("li", {},
    h("span", { class: "grow" }, `${short(v.start)} – ${v.end ? short(v.end) : "until you end it"}`, v.note ? h("span", { class: "muted" }, ` · ${v.note}`) : null),
    h("button", { type: "button", class: "danger", "aria-label": `Delete the vacation from ${v.start}`, onclick: run(async () => {
      await del(`/api/goals/vacations/${v.id}`); await goalsPage(el);
    }) }, "Delete")));
  const from = h("input", { type: "date", name: "start", "aria-label": "First day" });
  const until = h("input", { type: "date", name: "end", "aria-label": "Last day (optional)" });
  const note = h("input", { name: "note", placeholder: "Note (optional)", "aria-label": "Note" });
  const vf = h("form", { class: "row wrap" }, from, until, note, h("button", { class: "ghost" }, "Add vacation"));
  vf.addEventListener("submit", run(async () => {
    await post("/api/goals/vacations", { start: from.value || null, end: until.value || null, note: note.value });
    await goalsPage(el);
  }));
  fill(el, f, h("div", { class: "card" }, h("h3", {}, "Days off"),
    h("p", { class: "muted small" }, "Days off pause your goal streaks and habit streaks: they neither break nor extend them. Penalties still apply on days off."),
    days,
    h("h3", { class: "mt" }, "Vacation"),
    g.onVacation
      ? h("div", { class: "row" }, h("span", { class: "grow" }, "You're on vacation."),
        h("button", { type: "button", class: "primary", onclick: run(async () => { await post("/api/goals/vacations/end"); await goalsPage(el); }) }, "End vacation"))
      : h("div", { class: "row" }, h("button", { type: "button", class: "primary", onclick: run(async () => {
        if (!(await ask({ title: "Start vacation mode?", body: "From today until you end it, your goal and habit streaks are paused. Penalties still apply.", ok: "Start" }))) return;
        await post("/api/goals/vacations", {}); await goalsPage(el);
      }) }, "Start vacation now")),
    vac.length ? h("ul", { class: "plain mt" }, vac) : null,
    h("p", { class: "muted small mt" }, "Or plan one:"), vf));
}
