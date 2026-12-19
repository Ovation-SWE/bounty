// Needs you: one list of what is waiting on this person. Decisions happen in the detail pane.
//   offers to accept, captures to file, what you're stuck on, the offers you sent, and, as someone's
//   accountability partner, the tasks they missed that you haven't seen yet (the full list is #partner)

import { openDetail } from "../components/detail.js";
import { get } from "../lib/api.js";
import { state } from "../lib/store.js";
import { fill, fmtPts, fmtWhen, h } from "../lib/ui.js";
import { empty, linkRow } from "./common.js";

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
    const me = state.me.id;
    const [offers, inbox, members, stuck] = await Promise.all([
      get("/api/offers"), get("/api/capture"), get("/api/members"), get("/api/stuck")]);
    const nameOf = (id) => members.find((m) => m.id === id)?.name || "";
    const offerRow = (o, sub) => itemRow(o.title, sub, o.points, () => openDetail({ offer: o }), "offer");
    const toMe = offers.filter((o) => o.toUserId === me && o.status === "pending");
    const sent = offers.filter((o) => o.fromUserId === me && o.toUserId !== me);
    const fresh = state.summary?.counts.partnerNew || 0;
    const stuckRows = stuck.map((s) => itemRow(s.title, ["You said you're stuck.", s.note && `“${s.note}”`].filter(Boolean).join(" "),
      null, () => openDetail({ taskId: s.taskId }), "stuck"));

    const asks = state.summary?.counts.partnerRequests || 0;
    fill(main,
      asks ? linkRow("#settings/members", asks === 1 ? "Someone asked you to be their accountability partner"
        : `${asks} people asked you to be their accountability partner`, { ico: "people" }) : null,
      fresh ? linkRow("#partner", fresh === 1 ? "1 missed task from someone you partner" : `${fresh} missed tasks from people you partner`,
        { ico: "bell" }) : null,
      group("Offers", toMe.map((o) => offerRow(o, [`from ${o.from}`, o.due && `due ${fmtWhen(o.due)}`,
        o.penalty && `−${fmtPts(o.penalty)} if missed`].filter(Boolean).join(" · "))),
        "Nothing joins your list until you accept it. You can change the points, penalty or due time first."),
      inbox.length ? linkRow("#inbox", inbox.length === 1 ? "1 capture to file" : `${inbox.length} captures to file`, { ico: "inbox" }) : null,
      group("Stuck", stuckRows, "Open one and mark it resolved when you're moving again."),
      group("Offers you sent", sent.filter((o) => o.status === "pending").map((o) => offerRow(o, `to ${nameOf(o.toUserId)} · waiting`))),
      group("Answered offers", sent.filter((o) => o.status !== "pending").slice(0, 10).map((o) =>
        offerRow(o, `${nameOf(o.toUserId)}: ${o.status}` + (o.declineNote ? `, ${o.declineNote}` : "")))),
      !asks && !fresh && !toMe.length && !inbox.length && !stuckRows.length ? empty("Nothing needs you. Nice.") : null);
  },
};
