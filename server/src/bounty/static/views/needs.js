// Needs you: one list of what is waiting on this person. Decisions happen in the detail pane.
//   owner    offers to accept, captures to file, and where their change requests stand
//   partner  finished tasks to review, change requests to decide, and the offers they sent

import { openDetail } from "../components/detail.js";
import { get } from "../lib/api.js";
import { isOwner, state } from "../lib/store.js";
import { fill, fmtPts, fmtWhen, h } from "../lib/ui.js";
import { empty, linkRow, section } from "./common.js";

function itemRow(title, sub, pts, onclick, cls = "") {
  return h("li", { class: `task ${cls}` },
    h("button", { type: "button", class: "body", onclick }, h("span", { class: "title" }, title),
      sub ? h("div", { class: "meta" }, h("span", {}, sub)) : null),
    pts != null ? h("span", { class: "reward" }, fmtPts(pts)) : null);
}

function group(title, rows, hint = null) {
  if (!rows.length) return null;
  return h("section", { class: "group" },
    h("div", { class: "group-head" }, h("h2", {}, title), h("span", { class: "count" }, rows.length)),
    hint ? h("p", { class: "muted small" }, hint) : null,
    h("ul", { class: "tasks" }, rows));
}

export default {
  title: () => "Needs you",
  async render(main) {
    const owner = isOwner();
    const [review, changes, offers] = await Promise.all([
      get("/api/tasks", { status: "done" }), get("/api/changes"), get("/api/offers")]);
    const pending = offers.filter((o) => o.status === "pending");
    const offerRows = pending.map((o) => itemRow(o.title,
      [owner ? `from ${o.from}` : "waiting for them", o.due && `due ${fmtWhen(o.due)}`, o.penalty && `−${fmtPts(o.penalty)} if missed`].filter(Boolean).join(" · "),
      o.points, () => openDetail({ offer: o }), "offer"));
    const changeRows = changes.map((c) => itemRow(c.title, c.summary, null, () => openDetail({ change: c }), "change"));
    const c = state.summary?.counts || {};

    if (owner) {
      fill(main, 
        group("Offers", offerRows, "Nothing joins your list until you accept it."),
        c.inbox ? linkRow("#inbox", c.inbox === 1 ? "1 capture to file" : `${c.inbox} captures to file`, { ico: "inbox" }) : null,
        group("Waiting for your partner", changeRows, "Changes that ease a penalty need their approval."),
        state.hasPartner ? section("Awaiting review", review) : null,
        !pending.length && !c.inbox && !changes.length && !review.length ? empty("Nothing needs you. Nice.") : null);
    } else {
      const sent = offers.filter((o) => o.status !== "pending").slice(0, 10);
      fill(main, 
        section("To review", review, { empty: "Nothing to review." }),
        group("Change requests", changeRows, "Your partner asked to ease these. You decide."),
        group("Offers you sent", offerRows),
        sent.length ? group("Answered offers", sent.map((o) => itemRow(o.title, o.status + (o.declineNote ? `: ${o.declineNote}` : ""),
          o.points, () => openDetail({ offer: o }), "offer"))) : null);
    }
  },
};
