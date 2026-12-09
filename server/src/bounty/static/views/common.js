// Pieces several views share.

import { taskRow } from "../components/taskRow.js";
import { h, icon } from "../lib/ui.js";

export function section(title, tasks, { when = "full", actions = null, empty = null, cls = "" } = {}) {
  if (!tasks.length && !empty) return null;
  return h("section", { class: `group ${cls}` },
    title ? h("div", { class: "group-head" }, h("h2", {}, title), h("span", { class: "count" }, tasks.length || ""),
      h("span", { class: "spacer" }), actions) : null,
    tasks.length ? h("ul", { class: "tasks" }, tasks.map((t) => taskRow(t, { when })))
      : h("p", { class: "empty" }, empty));
}

/** A row that leads somewhere: "3 need you ›". */
export function linkRow(href, label, { ico = "chevron", count = null, cls = "" } = {}) {
  return h("a", { href, class: `link-row ${cls}` }, icon(ico), h("span", { class: "grow" }, label),
    count != null ? h("span", { class: "count" }, count) : null, icon("chevron", "ico sm muted"));
}

export const empty = (text) => h("p", { class: "empty" }, text);
