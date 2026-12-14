// Needs you: one list of what is waiting on this person, whichever member's lists they're viewing.
// Decisions happen in the detail pane.
//   your own   offers to accept, captures to file, and where your change requests and check-offs stand
//   reviewer   finished tasks to review and change requests to decide, for every member you review,
//              and the offers you sent

import { openDetail } from "../components/detail.js";
import { get } from "../lib/api.js";
import { state } from "../lib/store.js";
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
    const me = state.me.id;
    const self = { member: null }; // always this person's own view, even while looking at someone else's lists
    const reviewees = state.account.reviewees;
    const [mine, changes, offers, inbox, queue, members, stuck] = await Promise.all([
      state.account.hasPartner ? get("/api/tasks", { ...self, status: "done" }) : [],
      get("/api/changes", self), get("/api/offers", self), get("/api/capture", self),
      reviewees.length ? get("/api/review", self) : { tasks: [], changes: [] }, get("/api/members", self),
      reviewees.length ? get("/api/stuck", self) : []]);
    const stuckRows = stuck.filter((s) => s.userId !== me).map((s) => itemRow(`${s.member} is stuck on ${s.title}`,
      ["Not late, just stuck.", s.note && `“${s.note}”`].filter(Boolean).join(" "), null,
      () => openDetail({ taskId: s.taskId }), "stuck"));
    const nameOf = (id) => members.find((m) => m.id === id)?.name || "";
    const offerRow = (o, sub) => itemRow(o.title, sub, o.points, () => openDetail({ offer: o }), "offer");
    const changeRow = (c, sub) => itemRow(c.title, sub, null, () => openDetail({ change: c }), "change");

    const toMe = offers.filter((o) => o.toUserId === me && o.status === "pending");
    const sent = offers.filter((o) => o.fromUserId === me && o.toUserId !== me);
    const myChanges = changes.filter((c) => c.userId === me);
    const toReview = queue.tasks.map((t) => itemRow(t.title,
      [reviewees.length > 1 && nameOf(t.userId), t.doneAt && `finished ${fmtWhen(t.doneAt)}`].filter(Boolean).join(" · "),
      t.points, () => openDetail({ task: t })));

    fill(main,
      group("Offers", toMe.map((o) => offerRow(o, [`from ${o.from}`, o.due && `due ${fmtWhen(o.due)}`,
        o.penalty && `−${fmtPts(o.penalty)} if missed`].filter(Boolean).join(" · "))), "Nothing joins your list until you accept it."),
      inbox.length ? linkRow("#inbox", inbox.length === 1 ? "1 capture to file" : `${inbox.length} captures to file`, { ico: "inbox" }) : null,
      group("Stuck", stuckRows, "Answer in the task's comments; that marks it answered."),
      group("To review", toReview, reviewees.length > 1 ? "Checked off by the members you review." : null),
      group("Change requests", queue.changes.map((c) => changeRow(c, [nameOf(c.userId), c.summary].filter(Boolean).join(": "))),
        "They asked to ease these. You decide."),
      group(`Waiting for ${state.account.reviewer?.name || "your reviewer"}`, myChanges.map((c) => changeRow(c, c.summary)),
        "Changes that ease a penalty need their approval."),
      state.account.hasPartner && mine.length ? section("Awaiting review", mine) : null,
      group("Offers you sent", sent.filter((o) => o.status === "pending").map((o) => offerRow(o, `to ${nameOf(o.toUserId)} · waiting`))),
      group("Answered offers", sent.filter((o) => o.status !== "pending").slice(0, 10).map((o) =>
        offerRow(o, `${nameOf(o.toUserId)}: ${o.status}` + (o.declineNote ? `, ${o.declineNote}` : "")))),
      !toMe.length && !inbox.length && !toReview.length && !stuckRows.length && !queue.changes.length && !myChanges.length && !mine.length
        ? empty("Nothing needs you. Nice.") : null);
  },
};
