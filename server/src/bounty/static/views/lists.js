// Browse and the lists it leads to: inbox, no date, a project (by section) or no project, a label, finished, habits.

import { del, get, patch, post, scoped } from "../lib/api.js";
import { queued } from "../lib/capture.js";
import { go, link } from "../lib/router.js";
import { byDue, byPosition, changed, isMine, openTasks, projectByName, projectTree, sectionsOf, state } from "../lib/store.js";
import { ask, fill, h, icon, repeatText, run, toast } from "../lib/ui.js";
import { empty, linkRow, section } from "./common.js";
import { templateBar } from "../components/templates.js";
import { goalCard } from "./insights.js";
import { board, calendar, layoutSwitch } from "../components/layouts.js";
import { filterLinks } from "./filter.js";

const colorDot = (c) => h("span", { class: `dot-color${c ? ` c-${c}` : ""}`, "aria-hidden": "true" });

export const browse = {
  title: () => "Browse",
  render(main) {
    const c = state.summary?.counts || {};
    const open = openTasks();
    const count = (fn) => open.filter(fn).length || null;
    const tree = projectTree();
    const labels = [...state.structure.labels].sort((a, b) => (b.favorite - a.favorite) || a.position - b.position);
    fill(main,
      h("nav", { class: "browse", "aria-label": "Lists" },
        isMine() ? linkRow("#inbox", "Inbox", { ico: "inbox", count: c.inbox || null }) : null,
        linkRow("#needs", "Needs you", { ico: "bell", count: c.needsYou || null }),
        linkRow("#anytime", "No date", { ico: "browse", count: c.undated || null }),
        linkRow("#project", "No project", { ico: "folder", count: count((t) => !t.projectId) }),
        linkRow("#habits", "Habits", { ico: "flame" }),
        linkRow("#insights", "Insights", { ico: "chart" }),
        linkRow("#finished", "Finished", { ico: "check" })),
      h("div", { class: "group-head" }, h("h2", { class: "label" }, "Projects"), h("span", { class: "spacer" }),
        h("button", { type: "button", class: "ghost small", onclick: run(() => newProject()) }, icon("plus", "ico sm"), " Project")),
      h("nav", { class: "browse", "aria-label": "Projects" }, tree.map(({ project: p, depth }) =>
        h("div", { class: depth ? "tree" : "", style: depth ? `padding-left: ${depth * 1.25}rem` : null },
          linkRow(link("project", p.name), p.favorite ? `${p.name} ★` : p.name,
            { lead: colorDot(p.color), count: count((t) => t.projectId === p.id) })))),
      labels.length ? h("h2", { class: "label" }, "Labels") : null,
      h("nav", { class: "browse", "aria-label": "Labels" }, labels.map((l) =>
        linkRow(link("tag", l.name), `#${l.name}`, { lead: l.color ? colorDot(l.color) : icon("hash"),
          count: count((x) => x.tags.includes(l.name)) }))),
      ...filterLinks(),
      h("h2", { class: "label" }, "More"),
      h("nav", { class: "browse", "aria-label": "More" },
        linkRow("#points", "Points and history", { ico: "points" }),
        linkRow("#activity", "Activity", { ico: "history" }),
        linkRow("#points/apps", "Apps", { ico: "apps", count: c.pairs || null }),
        linkRow("#settings", "Settings", { ico: "gear" })));
  },
};

async function newProject(parentId = null) {
  const name = await ask({ title: parentId ? "New sub-project" : "New project", input: "Name", ok: "Add" });
  if (!name || !name.trim()) return;
  const p = await post(scoped("/api/projects"), { name: name.trim(), parentId });
  await changed();
  go("project", p.name);
}

const filtered = (title, keep, emptyText) => ({
  title,
  render(main, arg) {
    const ts = openTasks().filter((t) => keep(t, arg)).sort(byDue);
    fill(main, section(null, ts, { empty: emptyText }) || empty(emptyText));
  },
});

export const anytime = filtered(() => "No date", (t) => !t.due, "Every open task has a date.");

// --- a project: its sections in order, tasks by hand-set order, sub-tasks folded under their parent --------

export const project = {
  title: (name) => name || "No project",
  render(main, name) {
    const p = name ? projectByName(name) : null;
    const ts = openTasks().filter((t) => (p ? t.projectId === p.id : name ? t.project === name : !t.projectId)).sort(byPosition);
    if (!p) {  // no project (or one not loaded yet): a plain list
      fill(main, section(null, ts, { empty: name ? "Nothing open in this project." : "Every open task is in a project.", order: byPosition }));
      return;
    }
    const subs = state.structure.projects.filter((x) => x.parentId === p.id && !x.archived).sort(byPosition);
    const secs = sectionsOf(p.id);
    const loose = ts.filter((t) => !t.sectionId || !secs.some((s) => s.id === t.sectionId));
    const bar = h("div", { class: "project-bar" },
      colorDot(p.color),
      h("button", { type: "button", class: "ghost small", onclick: run(async () => {
        const n = await ask({ title: "New section", input: "Name", ok: "Add" });
        if (n && n.trim()) { await post("/api/sections", { projectId: p.id, name: n.trim() }); await changed(); }
      }) }, icon("plus", "ico sm"), " Section"),
      h("button", { type: "button", class: "ghost small", onclick: run(() => newProject(p.id)) }, icon("plus", "ico sm"), " Sub-project"),
      h("button", { type: "button", class: "ghost small", "aria-pressed": String(p.favorite), onclick: run(async () => {
        await patch(`/api/projects/${p.id}`, { favorite: !p.favorite }); await changed();
      }) }, p.favorite ? "★ Favorite" : "☆ Favorite"),
      h("button", { type: "button", class: "ghost small", onclick: run(() => editProject(p)) }, "Edit"),
      h("button", { type: "button", class: "ghost small", onclick: () => go("insights", p.name) }, icon("chart", "ico sm"), " Insights"),
      h("span", { class: "spacer" }),
      layoutSwitch(p.layout || "list", run(async (v) => { await patch(`/api/projects/${p.id}`, { layout: v }); await changed(); })));
    const sectionMenu = (s) => h("button", { type: "button", class: "ghost small", "aria-label": `Rename or delete ${s.name}`, onclick: run(async () => {
      const n = await ask({ title: `Section “${s.name}”`, body: "Rename it, or clear the name to delete it (its tasks stay in the project).", input: "Name", value: s.name, ok: "Save" });
      if (n === false) return;
      if (n.trim()) await patch(`/api/sections/${s.id}`, { name: n.trim() });
      else await del(`/api/sections/${s.id}`);
      await changed();
    }) }, "…");
    if (p.layout === "board") {
      fill(main, bar, board([{ title: "(No section)", tasks: loose, drop: `section:${p.id}:0`, project: false },
        ...secs.map((s) => ({ title: s.name, tasks: ts.filter((t) => t.sectionId === s.id), drop: `section:${p.id}:${s.id}`,
          actions: sectionMenu(s), project: false }))], { order: byPosition }));
      return;
    }
    if (p.layout === "calendar") {
      fill(main, bar, calendar(ts, `project:${p.id}`));
      return;
    }
    const sectionBlock = (s) => section(s.name, ts.filter((t) => t.sectionId === s.id), {
      project: false, order: byPosition, empty: "Nothing here yet.", drop: `section:${p.id}:${s.id}`, actions: sectionMenu(s) });
    fill(main, bar,
      subs.length ? h("nav", { class: "browse", "aria-label": "Sub-projects" }, subs.map((x) => linkRow(link("project", x.name), x.name, { lead: colorDot(x.color),
        count: openTasks().filter((t) => t.projectId === x.id).length || null }))) : null,
      section(null, loose, { project: false, order: byPosition, drop: `section:${p.id}:0`, empty: secs.length ? "Drop tasks here to take them out of a section." : null }),
      ...secs.map(sectionBlock),
      !ts.length && !secs.length ? empty("Nothing open in this project.") : null);
    const tbar = templateBar(p.name);
    if (tbar) main.prepend(tbar);
  },
};

async function editProject(p) {
  const n = await ask({ title: `Project “${p.name}”`, body: "Rename it, or clear the name to delete the project: its tasks keep going, with no project.", input: "Name", value: p.name, ok: "Save" });
  if (n === false) return;
  if (n.trim()) {
    await patch(`/api/projects/${p.id}`, { name: n.trim() });
    await changed();
    go("project", n.trim(), { replace: true });
  } else if (await ask({ title: `Delete “${p.name}”?`, body: "Its tasks stay, with no project; its sub-projects move up a level.", ok: "Delete", danger: true })) {
    await del(`/api/projects/${p.id}`);
    toast("Project deleted");
    await changed();
    go("browse", null, { replace: true });
  }
}

export const tag = filtered((t) => `#${t || ""}`, (t, tg) => t.tags.includes(tg), "Nothing open with this label.");

// --- inbox: captured lines waiting for points ----------------------------------------------------------

export const inbox = {
  title: () => "Inbox",
  async render(main) {
    if (!isMine()) { fill(main, empty("The inbox is each member's own. Switch back to your lists to see yours.")); return; }
    const items = await get("/api/capture");
    const n = queued();
    fill(main, 
      h("p", { class: "muted subtitle" }, "Lines you captured without points. Set the points to make them tasks."),
      n ? h("p", { class: "muted", role: "status" }, `${n} waiting to sync`) : null,
      items.length ? h("ul", { class: "tasks" }, items.map((i) => {
        const pts = h("input", { type: "number", min: "0.01", step: "any", placeholder: "pts", class: "pts", inputmode: "decimal",
          "aria-label": `Points for ${i.text}` });
        const file = run(async () => {
          if (!pts.value) { pts.focus(); throw new Error("Set the points first."); }
          await post(`/api/capture/${i.id}/file`, { points: Number(pts.value) });
          toast("Filed");
          await changed();
        });
        pts.addEventListener("keydown", (e) => { if (e.key === "Enter") file(e); });
        return h("li", { class: "task inbox" },
          h("div", { class: "body static" }, h("span", { class: "title" }, i.text)),
          h("div", { class: "row tight" }, pts,
            h("button", { type: "button", class: "primary", onclick: file }, "File"),
            h("button", { type: "button", class: "icon-btn", "aria-label": `Discard ${i.text}`, onclick: run(async () => {
              await del(`/api/capture/${i.id}`); toast("Discarded"); await changed();
            }) }, icon("trash"))));
      })) : empty("Inbox zero. Captured lines without points land here."));
  },
};

// --- finished -----------------------------------------------------------------------------------------

export const finished = {
  title: () => "Finished",
  async render(main) {
    let limit = 50;
    const draw = async () => {
      const [review, approved, rejected] = await Promise.all([
        get("/api/tasks", { status: "done", limit }), get("/api/tasks", { status: "approved", limit }),
        get("/api/tasks", { status: "rejected", limit })]);
      const all = [...review, ...approved, ...rejected].sort((a, b) => (b.doneAt || "").localeCompare(a.doneAt || ""));
      const days = new Map();
      for (const t of all.slice(0, limit)) {
        const k = t.doneAt ? new Date(t.doneAt).toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "short" }) : "Earlier";
        if (!days.has(k)) days.set(k, []);
        days.get(k).push(t);
      }
      fill(main, 
        ...[...days].map(([d, ts]) => section(d, ts)),
        all.length ? null : empty("Nothing finished yet."),
        all.length >= limit ? h("button", { type: "button", class: "ghost wide", onclick: run(async () => { limit += 50; await draw(); }) }, "Older") : null);
    };
    await draw();
  },
};

// --- habits -------------------------------------------------------------------------------------------

const DOT = { hit: ["●", "on time"], late: ["◐", "late"], miss: ["○", "missed"], rejected: ["✕", "rejected"] };
export const habits = {
  title: () => "Habits",
  async render(main) {
    const [ss, goals] = await Promise.all([get("/api/streaks"), get("/api/goals")]);
    fill(main, goalCard(goals), ss.length ? h("ul", { class: "streaks" }, ss.map((s) => h("li", { class: "streak" },
      h("div", { class: "body static" }, h("span", { class: "title" }, s.title),
        h("div", { class: "meta" },
          s.repeat ? h("span", {}, `↻ ${repeatText(s.repeat)}`) : null,
          s.recent.of ? h("span", {}, `${s.recent.hits} of the last ${s.recent.of}`) : h("span", {}, "no results yet"),
          s.best > s.current ? h("span", {}, `best ${s.best}`) : null,
          s.daysOff ? h("span", {}, `${s.daysOff} paused (days off)`) : null)),
      h("div", { class: "dots", role: "img", "aria-label": s.outcomes.slice(-10).map((o) => DOT[o][1]).join(", ") || "no results yet" },
        s.outcomes.slice(-10).map((o) => h("span", { class: `dot ${o}`, title: DOT[o][1] }, DOT[o][0]))),
      h("span", { class: "reward", title: "Current streak" }, s.current ? `🔥${s.current}` : "0"))))
      : empty("Repeating tasks show their streaks here."),
    ss.length ? h("p", { class: "muted small" }, "● on time · ◐ late · ○ missed · ✕ rejected") : null);
  },
};

