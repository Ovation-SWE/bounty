// Partner: accountability, both ways.
//   your partner      who hears when you miss a task, and the list they see (your missed tasks; #private ones are
//                     marked and never shown to them)
//   people you partner  the tasks they missed (not their private ones), the ones you gave them first. Opening this
//                     page marks them seen. You get no other access to their lists, and no say over them.
//   postponed         open tasks moved later again and again (2+ times in two weeks), for both: theirs (not private
//                     ones) and yours (what your partner sees)
// Choosing a partner and who may offer you tasks is in Settings › People.

import { get, post } from "../lib/api.js";
import { link } from "../lib/router.js";
import { changed, state } from "../lib/store.js";
import { fill, fmtPts, fmtWhen, h } from "../lib/ui.js";
import { empty } from "./common.js";

const OUTCOME = { open: "still open", doneLate: "done late", gone: "deleted" };

function failureRow(f, { mine = false } = {}) {
  const sub = [`due ${fmtWhen(f.due)}`, OUTCOME[f.outcome], f.penalty ? `−${fmtPts(f.penalty)} pts` : null,
    !mine && f.givenBy === state.me.id ? "you gave it" : f.givenName ? `from ${f.givenName}` : null,
    mine && f.private ? "private: your partner doesn't see this" : null].filter(Boolean).join(" · ");
  return h("li", { class: `task failure ${f.outcome}${f.private ? " private" : ""}` },
    h("div", { class: "body" }, h("span", { class: "title" }, f.title), h("div", { class: "meta" }, h("span", {}, sub))));
}

function postponedRow(p, { mine = false } = {}) {
  const sub = [`postponed ${p.count} times`, p.due ? `due ${fmtWhen(p.due)}` : null,
    !mine && p.givenBy === state.me.id ? "you gave it" : p.givenName ? `from ${p.givenName}` : null,
    mine && p.private ? "private: your partner doesn't see this" : null].filter(Boolean).join(" · ");
  return h("li", { class: `task postponed${p.private ? " private" : ""}` },
    h("div", { class: "body" }, h("span", { class: "title" }, p.title), h("div", { class: "meta" }, h("span", {}, sub))));
}

function group(title, rows, hint = null, emptyText = null) {
  if (!rows.length && emptyText === false) return null;
  return h("section", { class: "group" },
    h("div", { class: "group-head" }, h("h2", {}, title), rows.length ? h("span", { class: "count" }, rows.length) : null),
    hint ? h("p", { class: "muted small" }, hint) : null,
    rows.length ? h("ul", { class: "tasks" }, rows) : h("p", { class: "empty" }, emptyText || "Nothing here."));
}

export default {
  title: () => "Partner",
  async render(main) {
    const [feed, mine, moved] = await Promise.all([get("/api/partner/failures", { limit: 100 }), get("/api/failures", { limit: 50 }),
      get("/api/postponed")]);
    const p = state.account.partner;
    const settingsLink = h("a", { href: link("settings", "members") }, "Settings › People");
    fill(main,
      ...feed.members.flatMap((m) => [group(`${m.name} missed`, m.failures.map((f) => failureRow(f)),
        `${m.name} chose you as their accountability partner. Tasks you gave them come first.`,
        `Nothing missed. ${m.name} is on track.`),
        group(`${m.name} keeps postponing`, (m.postponed || []).map((p) => postponedRow(p)),
          "Moved later again and again in the last two weeks. A word from you might help.", false)]),
      group(p ? `What ${p.name} sees` : "Your missed tasks", mine.map((f) => failureRow(f, { mine: true })),
        p ? `${p.name} hears when you miss a task, except ones labelled #private. Nothing else of yours is shared.`
          : null, "Nothing missed."),
      group(p ? `Postponed: what ${p.name} sees` : "You keep postponing", moved.map((x) => postponedRow(x, { mine: true })),
        p ? "Tasks moved later twice or more in two weeks. Three times sends them a note (not for #private ones)." : null, false),
      !p ? h("p", { class: "muted" }, "You have no accountability partner. Choose one in ", settingsLink, ".") : null,
      !feed.members.length && !mine.length && !p ? empty("Nobody has chosen you as their partner yet.") : null);
    if (feed.new) { await post("/api/partner/failures/seen"); await changed(); }
  },
};
