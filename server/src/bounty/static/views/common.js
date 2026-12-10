// Pieces several views share.

import { taskRow } from "../components/taskRow.js";
import { h, icon } from "../lib/ui.js";

export function section(title, tasks, { when = "full", actions = null, empty = null, cls = "", project = true, order = null, drop = null } = {}) {
  if (!tasks.length && !empty) return null;
  return h("section", { class: `group ${cls}`, "data-drop": drop },
    title ? h("div", { class: "group-head" }, h("h2", {}, title), h("span", { class: "count" }, tasks.length || ""),
      h("span", { class: "spacer" }), actions) : null,
    tasks.length ? h("ul", { class: "tasks" }, taskTree(tasks, { when, project, order }))
      : h("p", { class: "empty" }, empty));
}

// Which tasks have their sub-tasks folded away, on this device.
const folded = new Set((() => { try { return JSON.parse(localStorage.getItem("bountyFolded") || "[]"); } catch { return []; } })());
const saveFolded = () => { try { localStorage.setItem("bountyFolded", JSON.stringify([...folded].slice(-500))); } catch { /* fine */ } };

/** Rows for `tasks`, each sub-task under its parent when both are in the list (others stand alone). The list
 *  order is kept for top-level rows; sub-tasks follow `order` (default: as given). */
export function taskTree(tasks, { when = "full", project = true, order = null } = {}) {
  const ids = new Set(tasks.map((t) => t.id));
  const kids = new Map();
  for (const t of tasks) {
    const p = ids.has(t.parentId) ? t.parentId : null;
    if (!kids.has(p)) kids.set(p, []);
    kids.get(p).push(t);
  }
  const rows = (parent) => {
    const list = kids.get(parent) || [];
    if (parent !== null && order) list.sort(order);
    return list.flatMap((t) => {
      const sub = kids.get(t.id);
      if (!sub) return [taskRow(t, { when, project })];
      const open = !folded.has(t.id);
      const ul = h("ul", { class: "subtasks", hidden: !open }, rows(t.id));
      const fold = h("button", { type: "button", class: "fold", "aria-expanded": String(open),
        "aria-label": `${open ? "Hide" : "Show"} ${sub.length} sub-tasks of ${t.title}`, onclick: () => {
          const now = ul.hidden;
          ul.hidden = !now;
          fold.setAttribute("aria-expanded", String(now));
          fold.setAttribute("aria-label", `${now ? "Hide" : "Show"} ${sub.length} sub-tasks of ${t.title}`);
          if (now) folded.delete(t.id); else folded.add(t.id);
          saveFolded();
        } }, icon("chevron", "ico sm"));
      return [taskRow(t, { when, project, fold }), h("li", { class: "subtree" }, ul)];
    });
  };
  return rows(null);
}

/** A row that leads somewhere: "3 need you ›". */
export function linkRow(href, label, { ico = "chevron", count = null, cls = "", lead = null } = {}) {
  return h("a", { href, class: `link-row ${cls}` }, lead || icon(ico), h("span", { class: "grow" }, label),
    count != null ? h("span", { class: "count" }, h("span", { class: "sr-only" }, ", "), count) : null, icon("chevron", "ico sm muted"));
}

export const empty = (text) => h("p", { class: "empty" }, text);
