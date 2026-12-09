// Browse and the lists it leads to: inbox, no date, a project, a tag, finished, habits.

import { del, get, post } from "../lib/api.js";
import { queued } from "../lib/capture.js";
import { link } from "../lib/router.js";
import { byDue, changed, isMine, openTasks, state } from "../lib/store.js";
import { fill, h, icon, repeatText, run, toast } from "../lib/ui.js";
import { empty, linkRow, section } from "./common.js";
import { templateBar } from "../components/templates.js";

export const browse = {
  title: () => "Browse",
  render(main) {
    const c = state.summary?.counts || {};
    const open = openTasks();
    const count = (fn) => open.filter(fn).length || null;
    fill(main, 
      h("nav", { class: "browse", "aria-label": "Lists" },
        isMine() ? linkRow("#inbox", "Inbox", { ico: "inbox", count: c.inbox || null }) : null,
        linkRow("#needs", "Needs you", { ico: "bell", count: c.needsYou || null }),
        linkRow("#anytime", "No date", { ico: "browse", count: c.undated || null }),
        linkRow("#habits", "Habits", { ico: "flame" }),
        linkRow("#finished", "Finished", { ico: "check" })),
      state.facets.projects.length ? h("h2", { class: "label" }, "Projects") : null,
      h("nav", { class: "browse" }, state.facets.projects.map((p) =>
        linkRow(link("project", p), p, { ico: "folder", count: count((t) => t.project === p) }))),
      state.facets.tags.length ? h("h2", { class: "label" }, "Tags") : null,
      h("nav", { class: "browse" }, state.facets.tags.map((t) =>
        linkRow(link("tag", t), `#${t}`, { ico: "hash", count: count((x) => x.tags.includes(t)) }))),
      h("h2", { class: "label" }, "More"),
      h("nav", { class: "browse" },
        linkRow("#points", "Points and history", { ico: "points" }),
        linkRow("#activity", "Activity", { ico: "history" }),
        linkRow("#points/apps", "Apps", { ico: "apps", count: c.pairs || null }),
        linkRow("#settings", "Settings", { ico: "gear" })));
  },
};

const filtered = (title, keep, emptyText) => ({
  title,
  render(main, arg) {
    const ts = openTasks().filter((t) => keep(t, arg)).sort(byDue);
    fill(main, section(null, ts, { empty: emptyText }) || empty(emptyText));
  },
});

export const anytime = filtered(() => "No date", (t) => !t.due, "Every open task has a date.");
const projectList = filtered((p) => p || "Project", (t, p) => t.project === p, "Nothing open in this project.");
export const project = {
  ...projectList,
  render(main, p) {
    projectList.render(main, p);
    const bar = templateBar(p);
    if (bar) main.prepend(bar);
  },
};
export const tag = filtered((t) => `#${t || ""}`, (t, tg) => t.tags.includes(tg), "Nothing open with this tag.");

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
    const ss = await get("/api/streaks");
    fill(main, ss.length ? h("ul", { class: "streaks" }, ss.map((s) => h("li", { class: "streak" },
      h("div", { class: "body static" }, h("span", { class: "title" }, s.title),
        h("div", { class: "meta" },
          s.repeat ? h("span", {}, `↻ ${repeatText(s.repeat)}`) : null,
          s.recent.of ? h("span", {}, `${s.recent.hits} of the last ${s.recent.of}`) : h("span", {}, "no results yet"),
          s.best > s.current ? h("span", {}, `best ${s.best}`) : null)),
      h("div", { class: "dots", role: "img", "aria-label": s.outcomes.slice(-10).map((o) => DOT[o][1]).join(", ") || "no results yet" },
        s.outcomes.slice(-10).map((o) => h("span", { class: `dot ${o}`, title: DOT[o][1] }, DOT[o][0]))),
      h("span", { class: "reward", title: "Current streak" }, s.current ? `🔥${s.current}` : "0"))))
      : empty("Repeating tasks show their streaks here."),
    ss.length ? h("p", { class: "muted small" }, "● on time · ◐ late · ○ missed · ✕ rejected") : null);
  },
};

