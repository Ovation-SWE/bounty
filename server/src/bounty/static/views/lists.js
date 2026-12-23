// Browse and the lists it leads to: inbox (no project), all tasks, no date, a project (by section), a label, finished, habits.

import { del, get, patch, post } from "../lib/api.js";
import { queued } from "../lib/capture.js";
import { go, link } from "../lib/router.js";
import { byDue, byPosition, captures, changed, openTasks, projectArg, projectByName, projectCounts, projectTree, sectionsOf, state } from "../lib/store.js";
import { ask, fill, fmtDate, fmtPts, h, icon, repeatText, run, showModal, toast } from "../lib/ui.js";
import { empty, linkRow, section } from "./common.js";
import { templateBar } from "../components/templates.js";
import { shareProject, teamPanel } from "../components/team.js";
import { goalCard } from "../components/goal.js";
import { board, calendar, layoutSwitch } from "../components/layouts.js";
import { filterLinks } from "./filter.js";
import { DIFFICULTY, POINT_STEPS } from "../components/pickers.js";

const colorDot = (c) => h("span", { class: `dot-color${c ? ` c-${c}` : ""}`, "aria-hidden": "true" });

// `local`: a view drawn from the state alone (lib/store.js), so it can be redrawn at once for a change of this
// device's. inbox and all also need the captured lines, which captures() keeps.

export const browse = {
  local: true,
  title: () => "Browse",
  render(main) {
    const c = state.summary?.counts || {};
    const open = openTasks();
    const per = projectCounts();
    const tagged = new Map();
    for (const t of open) for (const x of t.tags) tagged.set(x, (tagged.get(x) || 0) + 1);
    const tree = projectTree();
    const labels = [...state.structure.labels].sort((a, b) => (b.favorite - a.favorite) || a.position - b.position);
    fill(main,
      h("nav", { class: "browse", "aria-label": "Lists" },
        linkRow("#inbox", "Inbox", { ico: "inbox", count: ((c.inbox || 0) + (per.get(null) || 0)) || null }),
        linkRow("#all", "All tasks", { ico: "list", count: (open.length + (c.inbox || 0)) || null }),
        linkRow("#needs", "Needs you", { ico: "bell", count: c.needsYou || null }),
        linkRow("#anytime", "No date", { ico: "browse", count: c.undated || null }),
        linkRow("#habits", "Habits", { ico: "flame" }),
        linkRow("#insights", "Insights", { ico: "chart" }),
        state.summary?.allowance ? linkRow("#allowance", "Allowance", { ico: "clock", count: `${state.summary.allowance.remainingMin} min` }) : null,
        linkRow("#plan", "Plan the week", { ico: "upcoming" }),
        linkRow("#finished", "Finished", { ico: "check" })),
      h("div", { class: "group-head" }, h("h2", { class: "label" }, "Projects"), h("span", { class: "spacer" }),
        h("button", { type: "button", class: "ghost small", onclick: run(() => newProject()) }, icon("plus", "ico sm"), " Project")),
      h("nav", { class: "browse", "aria-label": "Projects" }, tree.map(({ project: p, depth }) =>
        h("div", { class: depth ? "tree" : "", style: depth ? `padding-left: ${depth * 1.25}rem` : null },
          linkRow(link("project", projectArg(p)), (p.favorite ? `${p.name} *` : p.name) + (p.mine === false ? ` · ${p.people[0]?.name}'s` : ""),
            { lead: p.shared ? icon("people") : colorDot(p.color), count: per.get(p.id) || null })))),
      labels.length ? h("h2", { class: "label" }, "Labels") : null,
      h("nav", { class: "browse", "aria-label": "Labels" }, labels.map((l) =>
        linkRow(link("tag", l.name), `#${l.name}`, { lead: l.color ? colorDot(l.color) : icon("hash"),
          count: tagged.get(l.name) || null }))),
      ...filterLinks(),
      h("h2", { class: "label" }, "More"),
      h("nav", { class: "browse", "aria-label": "More" },
        linkRow("#points", "Points and history", { ico: "points" }),
        linkRow("#activity", "Activity", { ico: "history" }),
        linkRow("#guide", "Guide", { ico: "book", count: c.guideNew ? `${c.guideNew} new` : null }),
        linkRow("#points/apps", "Apps", { ico: "apps", count: c.pairs || null }),
        linkRow("#settings", "Settings", { ico: "gear" })));
  },
};

async function newProject(parentId = null) {
  const name = await ask({ title: parentId ? "New sub-project" : "New project", input: "Name", ok: "Add" });
  if (!name || !name.trim()) return;
  const p = await post("/api/projects", { name: name.trim(), parentId });
  await changed();
  go("project", p.name);
}

const filtered = (title, keep, emptyText) => ({
  title,
  local: true,
  render(main, arg) {
    const ts = openTasks().filter((t) => keep(t, arg)).sort(byDue);
    fill(main, section(null, ts, { empty: emptyText }) || empty(emptyText));
  },
});

export const anytime = filtered(() => "No date", (t) => !t.due, "Every open task has a date.");

// --- a project: its sections in order, tasks by hand-set order, sub-tasks folded under their parent --------

export const project = {
  local: true,
  title: (name) => (name ? projectByName(name)?.name || name : "No project"),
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
    const owner = p.mine !== false;
    const team = p.shared || !owner ? teamPanel(p) : null;
    const bar = !owner ? h("div", { class: "project-bar" }, icon("people", "ico sm"),
      h("span", { class: "muted small" }, `${p.people[0]?.name || "Someone"}'s project, shared with you. Your tasks in it are yours.`))
      : h("div", { class: "project-bar" },
      colorDot(p.color),
      h("button", { type: "button", class: "ghost small", onclick: run(async () => {
        const n = await ask({ title: "New section", input: "Name", ok: "Add" });
        if (n && n.trim()) { await post("/api/sections", { projectId: p.id, name: n.trim() }); await changed(); }
      }) }, icon("plus", "ico sm"), " Section"),
      h("button", { type: "button", class: "ghost small", onclick: run(() => newProject(p.id)) }, icon("plus", "ico sm"), " Sub-project"),
      h("button", { type: "button", class: "ghost small", "aria-pressed": String(p.favorite), onclick: run(async () => {
        await patch(`/api/projects/${p.id}`, { favorite: !p.favorite }); await changed();
      }) }, p.favorite ? "[*] Favorite" : "[ ] Favorite"),
      h("button", { type: "button", class: "ghost small", onclick: run(() => editProject(p)) }, "Edit"),
      h("button", { type: "button", class: "ghost small", onclick: run(() => shareProject(p, p.people)) }, icon("people", "ico sm"), " Share"),
      h("button", { type: "button", class: "ghost small", onclick: () => go("insights", p.name) }, icon("chart", "ico sm"), " Insights"),
      h("span", { class: "spacer" }),
      layoutSwitch(p.layout || "list", run(async (v) => { await patch(`/api/projects/${p.id}`, { layout: v }); await changed(); })));
    const sectionMenu = (s) => !owner ? null : h("button", { type: "button", class: "ghost small", "aria-label": `Rename or delete ${s.name}`, onclick: run(async () => {
      const n = await ask({ title: `Section “${s.name}”`, body: "Rename it, or clear the name to delete it (its tasks stay in the project).", input: "Name", value: s.name, ok: "Save" });
      if (n === false) return;
      if (n.trim()) await patch(`/api/sections/${s.id}`, { name: n.trim() });
      else await del(`/api/sections/${s.id}`);
      await changed();
    }) }, "…");
    if (p.layout === "board") {
      fill(main, bar, team, board([{ title: "(No section)", tasks: loose, drop: `section:${p.id}:0`, project: false },
        ...secs.map((s) => ({ title: s.name, tasks: ts.filter((t) => t.sectionId === s.id), drop: `section:${p.id}:${s.id}`,
          actions: sectionMenu(s), project: false }))], { order: byPosition }));
      return;
    }
    if (p.layout === "calendar") {
      fill(main, bar, team, calendar(ts, `project:${p.id}`));
      return;
    }
    const sectionBlock = (s) => section(s.name, ts.filter((t) => t.sectionId === s.id), {
      project: false, order: byPosition, empty: "Nothing here yet.", drop: `section:${p.id}:${s.id}`, actions: sectionMenu(s) });
    fill(main, bar,
      subs.length ? h("nav", { class: "browse", "aria-label": "Sub-projects" }, subs.map((x) => linkRow(link("project", x.name), x.name, { lead: colorDot(x.color),
        count: projectCounts().get(x.id) || null }))) : null,
      section(null, loose, { project: false, order: byPosition, drop: `section:${p.id}:0`, empty: secs.length ? "Drop tasks here to take them out of a section." : null }),
      ...secs.map(sectionBlock),
      !ts.length && !secs.length ? empty(team ? "Nothing of yours open in this project." : "Nothing open in this project.") : null,
      team);
    const tbar = owner ? templateBar(p.name) : null;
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

// --- inbox: everything not in a project ------------------------------------------------------------------
// Whatever you add lands here unless you name a project: tasks with no project, and lines you captured without
// points (each with a row of points chips: one tap makes it a task). Drop a task on "Inbox" in the drag dock to
// bring it back here.

/** A captured line that still needs points: one "Set points" chip (docs/ux-review-fixes.md 5.2), or drag the row
 *  onto a points value in the dock (lib/dnd.js). `p` on the focused chip opens it too. */
export function captureRow(i) {
  const sug = i.suggested?.points;
  return h("li", { class: "task inbox capture", dataset: { capture: String(i.id), text: i.text, ...(sug ? { suggested: String(sug), basis: i.suggested.basis } : {}) } },
    h("div", { class: "body static" }, h("span", { class: "title" }, i.text),
      h("div", { class: "meta" }, h("span", { class: "status" }, "needs points"),
        sug ? h("span", { class: "muted" }, `usually ${fmtPts(sug)}`) : null)),
    h("button", { type: "button", class: "chip set-points", "aria-haspopup": "dialog", onclick: () => setPoints(i) },
      icon("points", "ico sm"), sug ? ` ${fmtPts(sug)} pts?` : " Set points"),
    h("button", { type: "button", class: "icon-btn", "aria-label": `Discard ${i.text}`, onclick: run(async () => {
      await del(`/api/capture/${i.id}`); toast("Discarded"); await changed();
    }) }, icon("trash")));
}

/** File a captured line as a task with `points` (and any other fields, e.g. a day or a project from a drop). */
export async function fileCapture(i, points, extra = {}) {
  await post(`/api/capture/${i.id}/file`, { points, ...extra });
  toast(`Filed: ${i.text} · ${fmtPts(points)} pts`);
  await changed();
}

/** The points sheet for a captured line: one tap on the scale files it. The member's usual value is marked. */
export function setPoints(i, extra = {}) {
  const sug = i.suggested?.points ?? null;
  const steps = sug && !POINT_STEPS.includes(sug) ? [...POINT_STEPS, sug].sort((a, b) => a - b) : POINT_STEPS;
  let dlg = null;
  const pickIt = run(async (v) => { dlg.close(); await fileCapture(i, v, extra); });
  const exact = h("input", { type: "number", min: "0.01", step: "any", inputmode: "decimal", class: "num-exact", placeholder: "exact",
    "aria-label": `Exact points for ${i.text}` });
  exact.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); if (Number(exact.value) > 0) pickIt(Number(exact.value)); } });
  dlg = h("dialog", { class: "sheet points-sheet", "aria-label": `Points for ${i.text}` }, h("form", { method: "dialog" },
    h("h3", {}, "Points for “", i.text, "”"),
    h("p", { class: "muted small" }, sug ? `What finishing it earns. Marked: what you usually give it (${i.suggested.basis}).`
      : "What finishing it earns. Tap one to make it a task."),
    h("div", { class: "chips pick-chips", role: "group", "aria-label": `Points for ${i.text}` },
      steps.map((v) => h("button", { type: "button", class: `chip${v === sug ? " suggested" : ""}`, title: v === sug ? "Like last time" : null,
        onclick: () => pickIt(v) }, fmtPts(v), " ", h("span", { class: "muted small" }, DIFFICULTY(v))))),
    h("div", { class: "row end" }, exact, h("button", { value: "cancel", class: "ghost" }, "Cancel"))));
  dlg.addEventListener("close", () => dlg.remove());
  dlg.addEventListener("click", (e) => { if (e.target === dlg) dlg.close(); });
  showModal(dlg);
  (dlg.querySelector(".chip.suggested") || dlg.querySelector(".chip"))?.focus();
}

export const inbox = {
  local: true,
  title: () => "Inbox",
  async render(main) {
    const loose = openTasks().filter((t) => !t.projectId).sort(byPosition);
    const items = await captures();
    const n = queued();
    fill(main,
      h("p", { class: "muted subtitle" }, "Everything you add that isn't in a project. Give a captured line points to make it a task: tap Set points, or drag it onto a points value."),
      n ? h("p", { class: "muted", role: "status" }, `${n} waiting to sync`) : null,
      items.length ? h("section", { class: "group" }, h("div", { class: "group-head" }, h("h2", {}, "Needs points"),
        h("span", { class: "count" }, items.length)), h("ul", { class: "tasks" }, items.map(captureRow))) : null,
      section(items.length ? "Tasks" : null, loose, { drop: "section:0:0", order: byPosition, project: false }),
      !items.length && !loose.length ? empty("Inbox zero. Anything you add without a project lands here.") : null);
  },
};

// --- all: every open task and every captured line, together ----------------------------------------------

const ALL_KEY = "bountyAllGroup";
const allGroup = () => { try { return localStorage.getItem(ALL_KEY) || "project"; } catch { return "project"; } };

export const all = {
  local: true,
  title: () => "All tasks",
  async render(main) {
    const ts = openTasks();
    const items = await captures();
    const by = allGroup();
    const seg = h("div", { class: "seg", role: "group", "aria-label": "Group by" },
      [["project", "Project"], ["date", "Date"], ["points", "Points"]].map(([v, l]) => h("button", { type: "button",
        class: by === v ? "on" : "", "aria-pressed": String(by === v), onclick: () => {
          try { localStorage.setItem(ALL_KEY, v); } catch { /* fine */ }
          // the app renders a view off-page, then moves it in: redraw the same way, into #view
          const box = h("div");
          all.render(box).then(() => fill(document.getElementById("view"), ...box.childNodes)).catch((e) => toast(e.message));
        } }, l)));
    const needs = items.length ? h("section", { class: "group" }, h("div", { class: "group-head" }, h("h2", {}, "No points yet"),
      h("span", { class: "count" }, items.length)), h("ul", { class: "tasks" }, items.map(captureRow))) : null;
    let groups = [];
    if (by === "project") {
      groups.push(["Inbox", ts.filter((t) => !t.projectId).sort(byPosition), "section:0:0"]);
      for (const { project: p, depth } of projectTree()) {
        groups.push([`${"› ".repeat(depth)}${p.name}`, ts.filter((t) => t.projectId === p.id).sort(byPosition), `project:${p.id}`]);
      }
    } else if (by === "date") {
      const day = (t) => { const d = new Date(t.due); return Math.round((new Date(d.getFullYear(), d.getMonth(), d.getDate()) - new Date(new Date().toDateString())) / 86400000); };
      const dated = ts.filter((t) => t.due).sort(byDue);
      groups = [["Overdue", dated.filter((t) => t.overdue)], ["Today", dated.filter((t) => !t.overdue && day(t) <= 0)],
        ["Tomorrow", dated.filter((t) => !t.overdue && day(t) === 1)], ["Next 7 days", dated.filter((t) => !t.overdue && day(t) > 1 && day(t) <= 7)],
        ["Later", dated.filter((t) => !t.overdue && day(t) > 7)], ["No date", ts.filter((t) => !t.due).sort(byPosition)]];
    } else {
      const sorted = [...ts].sort((a, b) => b.points - a.points || byDue(a, b));
      groups = [["Epic · 20 and up", sorted.filter((t) => t.points >= 20)], ["Hard · 8 to 13", sorted.filter((t) => t.points >= 8 && t.points < 20)],
        ["Medium · 3 to 5", sorted.filter((t) => t.points >= 3 && t.points < 8)], ["Easy · under 3", sorted.filter((t) => t.points < 3)]];
    }
    const total = ts.length + items.length;
    fill(main,
      h("div", { class: "project-bar" }, h("span", { class: "muted grow" }, `${total} open: dated or not, with points or still without`), seg),
      needs,
      ...groups.map(([title, list, drop]) => section(title, list, { drop, project: by !== "project", order: byPosition })),
      total ? null : empty("Nothing open. Add a task with + or q."));
  },
};

// --- finished -----------------------------------------------------------------------------------------

let limit = 50; // how far back it goes; a redraw keeps it
export const finished = {
  title: () => "Finished",
  async render(main, arg, { again = false } = {}) {
    if (!again) limit = 50;
    const draw = async () => {
      const [review, approved, rejected] = await Promise.all([
        get("/api/tasks", { status: "done", limit }), get("/api/tasks", { status: "approved", limit }),
        get("/api/tasks", { status: "rejected", limit })]);
      const all = [...review, ...approved, ...rejected].sort((a, b) => (b.doneAt || "").localeCompare(a.doneAt || ""));
      const days = new Map();
      for (const t of all.slice(0, limit)) {
        const k = t.doneAt ? fmtDate(new Date(t.doneAt), { weekday: "long", day: "numeric", month: "short" }) : "Earlier";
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
      h("span", { class: "reward", title: "Current streak" }, s.current ? `*${s.current}` : "0"))))
      : empty("Repeating tasks show their streaks here."),
    ss.length ? h("p", { class: "muted small" }, "● on time · ◐ late · ○ missed · ✕ rejected") : null);
  },
};

