// The allowance (#allowance: yours, or a reviewed member's): today's app time, why it is what it is, what gives
// time back, the forecast, and the pause. Also the "Pressure and recovery" settings page. Charts are inline SVG
// with a title, a description and the same numbers as a table, as in Insights.

import { api, del, get, post } from "../lib/api.js";
import { link } from "../lib/router.js";
import { changed, state } from "../lib/store.js";
import { ask, fill, fmtWhen, h, run, toast } from "../lib/ui.js";
import { startButton } from "../components/work.js";

const NS = "http://www.w3.org/2000/svg";
function s(tag, attrs = {}, ...kids) {
  const el = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) if (v != null && v !== false) el.setAttribute(k, v);
  for (const kid of kids.flat()) if (kid != null && kid !== false) el.append(kid);
  return el;
}

let seq = 0;
function figure(title, desc, svg, head, rows) {
  const id = `allow${++seq}`;
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-labelledby", `${id}t ${id}d`);
  svg.prepend(s("title", { id: `${id}t` }, title), s("desc", { id: `${id}d` }, desc));
  return h("figure", { class: "chart" }, h("figcaption", {}, title), svg,
    h("details", {}, h("summary", { class: "muted small" }, "Show as a table"),
      h("table", { class: "chart-table" }, h("thead", {}, h("tr", {}, head.map((x) => h("th", { scope: "col" }, x)))),
        h("tbody", {}, rows.map((r) => h("tr", {}, r.map((c, i) => (i ? h("td", {}, String(c)) : h("th", { scope: "row" }, String(c))))))))));
}

const mins = (n) => (n >= 60 ? `${Math.floor(n / 60)} h${n % 60 ? ` ${n % 60} min` : ""}` : `${n} min`);
const dayName = (iso) => new Date(iso).toLocaleDateString(undefined, { weekday: "long" });

/** Today as one bar: used, left from the budget, and the minutes given back. */
function todayBar(a) {
  const total = Math.max(1, a.budgetMin + a.bonusMin);
  const W = 320, H = 26;
  const used = Math.min(a.usedMin, total);
  const x = (n) => (W * n) / Math.max(total, a.usedMin);
  const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, class: "chart-svg allow-bar" },
    s("rect", { x: 0, y: 4, width: W, height: H - 8, rx: 6, class: "allow-left" }),
    a.bonusMin ? s("rect", { x: x(a.budgetMin), y: 4, width: x(a.bonusMin), height: H - 8, class: "allow-bonus" }) : null,
    s("rect", { x: 0, y: 4, width: x(used), height: H - 8, rx: 6, class: "allow-used" }));
  return figure("Today's app time", `${a.usedMin} of ${total} minutes used; ${a.remainingMin} left, ${a.bonusMin} of them given back for work.`,
    svg, ["", "Minutes"], [["Budget", a.budgetMin], ["Given back", a.bonusMin], ["Used", a.usedMin], ["Left", a.remainingMin]]);
}

/** The forecast if nothing gets done: today and in 1, 3, 7 and 14 days. */
function forecastChart(a) {
  const pts = [{ inDays: 0, allowanceMin: a.budgetMin }, ...a.forecast];
  const W = 320, H = 120, P = 18;
  const top = Math.max(a.defaultMin, 1);
  const x = (d) => P + ((W - 2 * P) * d) / 14;
  const y = (v) => H - P - ((H - 2 * P) * v) / top;
  const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, class: "chart-svg" },
    s("line", { x1: P, x2: W - P, y1: y(a.floorMin), y2: y(a.floorMin), class: "allow-floor" }),
    s("text", { x: W - P, y: y(a.floorMin) - 3, "text-anchor": "end", class: "axis" }, `floor ${a.floorMin}`),
    s("polyline", { points: pts.map((p) => `${x(p.inDays)},${y(p.allowanceMin)}`).join(" "), class: "allow-line" }),
    pts.map((p) => s("circle", { cx: x(p.inDays), cy: y(p.allowanceMin), r: 3, class: "allow-dot" },
      s("title", {}, `${p.inDays ? `In ${p.inDays} days` : "Today"}: ${p.allowanceMin} min`))),
    s("text", { x: P, y: H - 3, class: "axis" }, "today"), s("text", { x: W - P, y: H - 3, "text-anchor": "end", class: "axis" }, "14 days"));
  return figure("If nothing gets done", "The daily allowance over the next two weeks if no task is finished.",
    svg, ["When", "Minutes", "Because of"],
    pts.map((p) => [p.inDays ? `In ${p.inDays} days` : "Today", p.allowanceMin, p.because?.title || ""]));
}

function sentence(a) {
  if (a.pausedUntil) return `Paused until ${new Date(`${a.pausedUntil}T12:00`).toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "short" })}: the full allowance. Penalties and points are unchanged.`;
  if (!a.binding.length) return "Nothing pressing, so it's the full allowance.";
  const first = a.binding[0].title;
  const more = a.binding.length > 1 ? ` and ${a.binding.length - 1} more` : "";
  if (a.bindingOverdue) return `Today's time is ${mins(a.budgetMin)}: “${first}”${more} slipped past due and needs about ${mins(a.demandMin)}.`;
  const tight = a.forecast.find((f) => f.inDays <= 7 && f.allowanceMin <= a.budgetMin * 0.7);
  const when = tight ? `Tightening ${dayName(new Date(Date.now() + tight.inDays * 864e5))}` : `Today's time is ${mins(a.budgetMin)}`;
  return `${when} because “${first}”${more} needs about ${mins(a.demandMin)} before ${fmtWhen(a.bindingDeadline)}, with about ${mins(a.capacityMin)} of focus time to do it in.`;
}

export default {
  title: () => "Allowance",
  back: () => "#points",
  async render(main) {
    const a = await get("/api/allowance");
    if (!a.enabled) {
      fill(main, h("div", { class: "card" }, h("h3", {}, "The allowance is off"),
        h("p", { class: "muted" }, "With it on, your apps get minutes a day instead of only points: the full time when things are calm, "
          + "less as deadlines close in (never below a floor, and never less later in the same day). Work sessions give time back."),
        h("button", { type: "button", class: "primary", onclick: run(async () => {
          await api("PUT", "/api/allowance/settings", { allowanceMode: true });
          toast("The allowance is on"); await changed();
        }) }, "Turn it on"),
        h("p", {}, h("a", { href: link("settings", "recovery") }, "Pressure and recovery settings"))));
      return;
    }
    const giveBack = a.binding.map((b) => {
      const t = state.tasks.find((x) => x.id === b.taskId) || { id: b.taskId, title: b.title, userId: null };
      return h("li", { class: "row" }, h("a", { class: "grow", href: `#task-${b.taskId}` }, b.title),
        h("span", { class: "muted small" }, `about ${mins(b.minutes)}`), startButton(t));
    });
    const pauseCard = h("div", { class: "card" }, h("h3", {}, "A hard week?"),
      a.pausedUntil
        ? h("div", {}, h("p", { class: "muted" }, `Paused until ${a.pausedUntil}.`),
          h("button", { type: "button", class: "ghost", onclick: run(async () => {
            await del("/api/pause"); toast("Pause ended"); await changed();
          }) }, "End the pause"))
        : h("div", {}, h("p", { class: "muted" }, "Pause for up to 14 days (in any 30): the full allowance. "
          + "Penalties and points don't change."),
        h("button", { type: "button", class: "ghost", onclick: run(async () => {
          const days = await ask({ title: "Pause for how many days?", body: "From today, 1 to 14.", input: "Days", value: "7", ok: "Pause" });
          if (!days) return;
          await post("/api/pause", { days: Number(days) });
          toast("Paused. Take care."); await changed();
        }) }, "Pause")));
    fill(main,
      h("p", { class: "lead", role: "status" }, `${mins(a.remainingMin)} left today.`),
      todayBar(a),
      h("p", {}, sentence(a)),
      a.binding.length ? h("div", { class: "card" }, h("h3", {}, "What gives time back"),
        h("p", { class: "muted small" }, `A work session gives back up to ${a.reliefCapMin} min today. Finishing one of these raises tomorrow's time.`),
        h("ul", { class: "plain give-back" }, giveBack)) : null,
      forecastChart(a),
      pauseCard,
      h("p", { class: "muted small" }, `Apps see only the minutes and a short note, never your task names. `,
        h("a", { href: link("settings", "recovery") }, "Settings")));
  },
};

// --- settings: pressure and recovery -----------------------------------------------------------------------

const FIELDS = [
  ["Overdue notices", [
    ["softFail", "Calm overdue notices (no red, one action)", "bool"],
    ["showPenaltyInNotice", "Say the points in the notice", "bool"],
    ["rescueHours", "Re-plan within this many hours after due and there's no penalty", "int"],
  ]],
  ["Coming back", [
    ["comebackDays", "Show welcome-back after this many days away", "int"],
    ["nudgeDays", "One gentle note after this many days away (0: never)", "int"],
    ["weeklyReviewDay", "Plan the week on (mon to sun, or off)", "text"],
  ]],
  ["The allowance", [
    ["allowanceMode", "Apps get minutes a day, set by how tight deadlines are", "bool"],
    ["allowanceDefaultMin", "Minutes on a calm day", "int"],
    ["allowanceFloorMin", "Never fewer than", "int"],
    ["focusMinPerDay", "Focus minutes you have in a day", "int"],
    ["workWindow", "When you work (e.g. 08:00-22:00)", "text"],
    ["defaultEffortMin", "Minutes a task takes when it has no effort", "int"],
    ["horizonDays", "Look this many days ahead", "int"],
    ["maxDropPerDay", "Largest fall from one day to the next (0.25 = a quarter)", "num"],
    ["reliefCapMin", "Most minutes work sessions give back in a day", "int"],
    ["reliefRate", "Minutes given back per minute worked", "num"],
    ["curve", "Curve (1 straight; above 1 gentler at first)", "num"],
    ["gateOnDebt", "Debt locks apps too", "bool"],
    ["pointsExtend", "Points buy time past the allowance", "bool"],
    ["priceK", "How much pressure raises that price", "num"],
  ]],
];

/** Gentle, Standard, Firm: one tap sets how hard a slip lands. The fields below stay for fine tuning. */
function presetPicker(ps, el) {
  const label = { gentle: "Gentle", standard: "Standard", firm: "Firm" };
  return h("div", { class: "card" },
    h("h3", {}, "How hard should a slip land?"),
    h("div", { class: "chips pick-chips", role: "radiogroup", "aria-label": "How hard a slip lands" },
      ps.presets.map((p) => h("button", { type: "button", role: "radio", "aria-checked": String(ps.current === p.name),
        class: `chip${ps.current === p.name ? " on" : ""}`, title: p.text,
        onclick: run(async () => {
          await api("PUT", "/api/allowance/presets", { name: p.name });
          toast(`${label[p.name]}: ${p.text}`);
          await recoveryPage(el);
        }) }, label[p.name] || p.name))),
    h("p", { class: "muted small" }, ps.current ? ps.presets.find((p) => p.name === ps.current).text
      : "Your own mix: some settings below were changed by hand. Pick one to start from it."));
}

export async function recoveryPage(el) {
  const [cur, ps] = await Promise.all([get("/api/allowance/settings"), get("/api/allowance/presets")]);
  const form = h("form", { class: "card fields" });
  for (const [title, fields] of FIELDS) {
    form.append(h("h3", { class: "wide" }, title));
    for (const [key, label, kind] of fields) {
      const input = kind === "bool"
        ? h("input", { type: "checkbox", name: key, checked: Boolean(cur[key]) })
        : h("input", { name: key, value: cur[key] ?? "",
          ...(kind === "text" ? {} : { type: "number", step: kind === "int" ? "1" : "0.05", min: "0" }) });
      form.append(h("label", { class: kind === "bool" ? "field check" : "field" },
        kind === "bool" ? input : null, h("span", {}, label), kind === "bool" ? null : input));
    }
  }
  form.append(h("div", { class: "row wide" }, h("button", { class: "primary" }, "Save")));
  form.addEventListener("submit", run(async (e) => {
    e?.preventDefault?.();
    const body = {};
    for (const [, fields] of FIELDS) {
      for (const [key, , kind] of fields) {
        const input = form.elements[key];
        if (!input) continue;
        const v = kind === "bool" ? input.checked : kind === "text" ? input.value.trim() : input.value === "" ? null : Number(input.value);
        if (v !== cur[key]) body[key] = v;
      }
    }
    if (!Object.keys(body).length) { toast("Nothing changed"); return; }
    Object.assign(cur, await api("PUT", "/api/allowance/settings", body));
    toast("Saved");
    await changed();
    await recoveryPage(el); // the preset it now matches, if any
  }));
  fill(el, h("p", { class: "muted" }, "How Bounty handles slipping and coming back, and the daily app time. "
    + "Points and penalties work as before."), presetPicker(ps, el), form,
    h("p", {}, h("a", { href: "#allowance" }, "See today's allowance")));
}
