// The command palette (Cmd/Ctrl+K, or "/" to search): go anywhere, add a task, find one (full-text search),
// open a saved filter or run what you typed as a filter query.
// Arrow keys move, Enter runs, Escape closes.

import { get } from "../lib/api.js";
import { go } from "../lib/router.js";
import { state } from "../lib/store.js";
import { fill, fmtPts, fmtWhen, h, icon, run as runSafe, showModal } from "../lib/ui.js";
import { aiOn } from "../lib/ai.js";
import { runAiFilter } from "./assist.js";
import { openDetail } from "./detail.js";
import { openOffer, openQuickAdd } from "./quickAdd.js";

let dlg = null;

function commands() {
  const c = [
    ["Today", "today", () => go("today"), "g t"],
    ["Upcoming", "upcoming", () => go("upcoming"), "g u"],
    ["Needs you", "bell", () => go("needs"), "g n"],
    ["Browse", "browse", () => go("browse"), "g b"],
    ["Points and history", "points", () => go("points"), "g p"],
    ["All tasks", "list", () => go("all"), "g a"],
    ["Habits", "flame", () => go("habits")],
    ["Insights", "chart", () => go("insights")],
    ["Plan the week", "upcoming", () => go("plan")],
    ["Finished", "check", () => go("finished")],
    ["Guide: how to use Bounty", "book", () => go("guide"), "g g"],
    ["What's new", "book", () => go("guide")],
    ["Activity", "history", () => go("activity")],
    ["Settings", "gear", () => go("settings"), "g s"],
    ["Give a task to someone (or anyone)", "user", () => openOffer()],
  ];
  c.splice(2, 0, ["Inbox", "inbox", () => go("inbox"), "g i"]);
  if (state.summary?.allowance) c.push(["Allowance", "clock", () => go("allowance")]);
  c.push(["New filter", "filter", () => go("query", "")]);
  for (const f of state.structure.filters || []) c.push([`Filter: ${f.name}`, "filter", () => go("filter", String(f.id)), f.query]);
  for (const p of state.facets.projects) c.push([`Project: ${p}`, "folder", () => go("project", p)]);
  for (const t of state.facets.tags) c.push([`Label: #${t}`, "hash", () => go("tag", t)]);
  return c;
}

export function openPalette(initial = "") {
  if (!state.me) return;
  dlg?.close();
  const input = h("input", { type: "search", placeholder: "Search tasks, or jump to…", "aria-label": "Search or run a command",
    autocomplete: "off", role: "combobox", "aria-expanded": "true", "aria-controls": "paletteList" });
  input.value = initial;
  const list = h("ul", { class: "palette-list", id: "paletteList", role: "listbox", "aria-label": "Results" });
  dlg = h("dialog", { class: "palette", "aria-label": "Command palette" }, h("div", { class: "palette-in" }, icon("search"), input), list);
  dlg.addEventListener("close", () => { dlg.remove(); dlg = null; });
  dlg.addEventListener("click", (e) => { if (e.target === dlg) dlg.close(); });

  let items = [], sel = 0, seq = 0, timer;
  const run = (i) => { const it = items[i]; if (!it) return; dlg.close(); it.run(); };
  const draw = () => {
    fill(list, ...items.map((it, i) => h("li", {
      role: "option", id: `pal-${i}`, "aria-selected": String(i === sel), class: i === sel ? "on" : "",
      onclick: () => run(i), onmousemove: () => { if (sel !== i) { sel = i; draw(); } },
    }, icon(it.icon), h("span", { class: "grow" }, it.label), it.hint ? h("span", { class: "muted small" }, it.hint) : null)));
    input.setAttribute("aria-activedescendant", items.length ? `pal-${sel}` : "");
    list.querySelector(".on")?.scrollIntoView({ block: "nearest" });
  };
  const update = () => {
    const q = input.value.trim().toLowerCase();
    const cmds = commands().filter(([l]) => !q || l.toLowerCase().includes(q))
      .map(([label, ic, fn, key]) => ({ label, icon: ic, run: fn, hint: key }));
    const typed = input.value.trim();
    const add = q ? [{ label: `Add “${typed}”`, icon: "plus", run: () => openQuickAdd(typed) },
      { label: `Search for “${typed}”`, icon: "search", run: () => go("search", typed), hint: "all results" },
      { label: `Filter: ${typed}`, icon: "filter", run: () => go("query", typed), hint: "run as a query" }]
      : [{ label: "Add a task", icon: "plus", run: () => openQuickAdd(), hint: "q" }];
    if (q && aiOn()) {
      const t = input.value.trim();
      add.push({ label: `Ask AI: “${t}”`, icon: "spark", run: () => runSafe(() => runAiFilter(t))() });
    }
    items = q ? [...cmds.slice(0, 5), ...add] : [...add, ...cmds];
    sel = 0;
    draw();
    clearTimeout(timer);
    if (q.length < 2) return;
    timer = setTimeout(async () => {
      const mine = ++seq;
      const found = await get("/api/search", { q: input.value.trim(), limit: 12 }).catch(() => []);
      if (mine !== seq || !dlg) return;
      const hits = found.map((t) => ({ label: t.title, icon: t.status === "open" ? "today" : "check",
        hint: [t.due && fmtWhen(t.due), `${fmtPts(t.points)} pts`, t.status !== "open" && t.status].filter(Boolean).join(" · "),
        run: () => openDetail({ task: t }) }));
      items = [...hits, ...items];
      draw();
    }, 180);
  };
  input.addEventListener("input", update);
  input.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown") { sel = Math.min(items.length - 1, sel + 1); draw(); e.preventDefault(); }
    else if (e.key === "ArrowUp") { sel = Math.max(0, sel - 1); draw(); e.preventDefault(); }
    else if (e.key === "Enter") { run(sel); e.preventDefault(); }
    // A search field's own Escape only clears it: close the palette in one press.
    else if (e.key === "Escape") { e.preventDefault(); dlg.close(); }
  });
  showModal(dlg);
  update();
  input.focus();
}
