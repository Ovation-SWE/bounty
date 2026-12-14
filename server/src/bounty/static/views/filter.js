// Filters and search. #filter/<id> runs a saved filter, #query/<text> runs a typed query, #search/<text>
// searches titles, notes and comments. A filter's groups (comma-separated parts) are sections in a list,
// columns on a board (or, with one group, columns by priority), and all fall on one calendar.

import { board, calendar, layoutSwitch } from "../components/layouts.js";
import { taskRow } from "../components/taskRow.js";
import { del, get, patch, post, scoped } from "../lib/api.js";
import { go, link } from "../lib/router.js";
import { changed, state } from "../lib/store.js";
import { ask, fill, h, icon, run, toast } from "../lib/ui.js";
import { empty, linkRow, section } from "./common.js";

export const filterById = (id) => state.structure.filters.find((f) => f.id === Number(id)) || null;
export const colorDot = (c) => h("span", { class: `dot-color${c ? ` c-${c}` : ""}`, "aria-hidden": "true" });

const COLORS = ["", "red", "orange", "yellow", "green", "teal", "blue", "purple", "pink", "grey"];
const LOCAL = "bountyQueryLayout";
const localLayout = () => { try { return localStorage.getItem(LOCAL) || "list"; } catch { return "list"; } };

/** The box to type a query in, with a live check that says where it went wrong. */
function queryBox(value, onRun) {
  const input = h("input", { type: "search", value, placeholder: "today | overdue, @Work & p1", "aria-label": "Filter query",
    autocomplete: "off", spellcheck: "false", class: "query-input" });
  const hint = h("p", { class: "query-hint muted small", role: "status" });
  let timer, seq = 0;
  input.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      const mine = ++seq;
      const v = input.value.trim();
      const r = v ? await get("/api/filter/check", { query: v, member: null }).catch(() => null) : null;
      if (mine !== seq) return;
      hint.textContent = !r ? "" : r.ok ? (r.groups.length > 1 ? `${r.groups.length} groups` : "") : r.error;
      hint.classList.toggle("err", Boolean(r && !r.ok));
    }, 250);
  });
  const form = h("form", { class: "query-form", role: "search", onsubmit: (e) => { e.preventDefault(); if (input.value.trim()) onRun(input.value.trim()); } },
    icon("filter", "ico muted"), input, h("button", { class: "primary small" }, "Run"));
  return h("div", {}, form, hint, h("details", { class: "query-help muted small" }, h("summary", {}, "How to write a filter"),
    h("p", {}, "Terms: today, tomorrow, overdue, no date, next 7 days, due before: dec 24, p1–p4, @project, @@project (with sub-projects), #label, /section, subtask, recurring, no labels, points > 10, search: words, status: approved."),
    h("p", {}, "Join with & (and), | (or), ! (not) and ( ). A comma makes another group: overdue, today.")));
}

/** Tasks laid out as a list, board or calendar. `groups`: [{name, tasks}]. */
export function laidOut(groups, layout, key) {
  const all = [...new Map(groups.flatMap((g) => g.tasks).map((t) => [t.id, t])).values()];
  if (layout === "calendar") return calendar(all, key);
  if (layout === "board") {
    if (groups.length > 1) return board(groups.map((g) => ({ title: g.name, tasks: g.tasks })));
    return board([1, 2, 3, 4].map((p) => ({ title: p === 4 ? "No priority" : `P${p}`, tasks: all.filter((t) => t.priority === p),
      drop: `priority:${p}`, cls: `prio-${p}` })));
  }
  const multi = groups.length > 1;
  const parts = groups.map((g) => section(multi ? g.name : null, g.tasks, { empty: multi ? "Nothing here." : null }));
  return h("div", {}, parts, all.length ? null : empty("No tasks match this filter."));
}

async function editFilter(f) {
  const name = await ask({ title: f ? `Filter “${f.name}”` : "Save this filter", body: f ? "Rename it, or clear the name to delete it." : "",
    input: "Name", value: f?.name || "", ok: "Save" });
  return name === false ? null : name.trim();
}

function filterView({ saved }) {
  return {
    title: (arg) => (saved ? filterById(arg)?.name || "Filter" : "Filter"),
    back: () => "#browse",
    async render(main, arg) {
      const f = saved ? filterById(arg) || await get(`/api/filters/${Number(arg)}`, { member: null }).catch(() => null) : null;
      if (saved && !f) { fill(main, empty("This filter is gone.")); return; }
      const query = saved ? f.query : arg || "";
      const layout = saved ? f.layout : localLayout();
      const setLayout = run(async (v) => {
        if (saved) { await patch(`/api/filters/${f.id}`, { layout: v }); await changed(); }
        else { try { localStorage.setItem(LOCAL, v); } catch { /* fine */ } go("query", query, { replace: true }); }
      });
      const box = queryBox(query, (q) => (saved && q !== f.query ? saveQuery(f, q) : go("query", q)));
      const tools = h("div", { class: "project-bar" },
        saved ? colorDot(f.color) : null,
        layoutSwitch(layout, setLayout),
        h("span", { class: "spacer" }),
        saved ? h("button", { type: "button", class: "ghost small", "aria-pressed": String(f.favorite),
          onclick: run(async () => { await patch(`/api/filters/${f.id}`, { favorite: !f.favorite }); await changed(); }) },
        f.favorite ? "[*] Favorite" : "[ ] Favorite") : null,
        saved ? h("select", { class: "small-select", "aria-label": "Colour", onchange: run(async (e) => {
          await patch(`/api/filters/${f.id}`, { color: e.target.value }); await changed(); }) },
        COLORS.map((c) => h("option", { value: c, selected: c === f.color }, c || "no colour"))) : null,
        saved ? h("button", { type: "button", class: "ghost small", onclick: run(async () => {
          const name = await editFilter(f);
          if (name === null) return;
          if (name) { await patch(`/api/filters/${f.id}`, { name }); await changed(); }
          else if (await ask({ title: `Delete “${f.name}”?`, ok: "Delete", danger: true })) {
            await del(`/api/filters/${f.id}`); toast("Filter deleted"); await changed(); go("browse", null, { replace: true });
          }
        }) }, "Edit") : query ? h("button", { type: "button", class: "ghost small", onclick: run(async () => {
          const name = await editFilter(null);
          if (!name) return;
          const nf = await post(scoped("/api/filters"), { name, query, layout });
          await changed();
          go("filter", String(nf.id), { replace: true });
        }) }, icon("plus", "ico sm"), " Save") : null);
      if (!query) { fill(main, box, empty("Type a filter and press Run.")); return; }
      let res;
      try { res = await get("/api/filter", { query }); } catch (e) { fill(main, box, tools, h("p", { class: "err" }, e.message)); return; }
      fill(main, box, tools, laidOut(res.groups, layout, saved ? `filter:${f.id}` : `query:${query}`));
    },
  };
}

async function saveQuery(f, q) {
  try {
    await patch(`/api/filters/${f.id}`, { query: q });
    toast("Filter saved");
    await changed();
  } catch (e) { toast(e.message); }
}

export const filter = filterView({ saved: true });
export const query = filterView({ saved: false });

export const search = {
  title: (q) => (q ? `“${q}”` : "Search"),
  back: () => "#browse",
  async render(main, q) {
    const input = h("input", { type: "search", value: q || "", placeholder: "Search titles, notes and comments", "aria-label": "Search", class: "query-input" });
    const form = h("form", { class: "query-form", role: "search", onsubmit: (e) => { e.preventDefault(); if (input.value.trim()) go("search", input.value.trim()); } },
      icon("search", "ico muted"), input, h("button", { class: "primary small" }, "Search"));
    if (!q) { fill(main, form); input.focus(); return; }
    const found = await get("/api/search", { q, limit: 100 });
    fill(main, form,
      found.length ? h("ul", { class: "tasks" }, found.flatMap((t) => [taskRow(t),
        t.snippet && t.snippet !== t.title ? h("li", { class: "snippet muted small" }, t.snippet) : null]))
        : empty("Nothing found. Search matches whole words from their start, in titles, notes and comments."),
      h("p", { class: "muted small" }, h("a", { href: link("query", `search: ${q} & all`) }, "Show as a filter (with layouts)")));
  },
};

/** Saved filters for Browse ("Filters & Labels"). */
export function filterLinks() {
  const fs = state.structure.filters;
  return [
    h("div", { class: "group-head" }, h("h2", { class: "label" }, "Filters"), h("span", { class: "spacer" }),
      h("a", { class: "ghost small button-link", href: link("query", "") }, icon("plus", "ico sm"), " Filter")),
    fs.length ? h("nav", { class: "browse", "aria-label": "Filters" }, fs.map((f) => linkRow(link("filter", String(f.id)), f.favorite ? `${f.name} *` : f.name,
      { lead: f.color ? colorDot(f.color) : icon("filter") })))
      : h("p", { class: "muted small" }, "Save a query, like “today | overdue”, to come back to it."),
  ];
}
