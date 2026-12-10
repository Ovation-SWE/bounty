// Points: the balance, a bonus or fine (the reviewer's, or yours with no reviewer), history, and paired apps.
// Each member has their own wallet; a reviewer looking at a member's lists sees (and adjusts) that member's.

import { del, get, post, scoped } from "../lib/api.js";
import { go } from "../lib/router.js";
import { changed, isMine, reviewing, state } from "../lib/store.js";
import { ask, fill, fmtPts, fmtWhen, h, run, toast } from "../lib/ui.js";
import { empty } from "./common.js";

const KIND = { earn: "Earned", revoke: "Taken back", penalty: "Penalty", spend: "Spent", adjust: "Adjustment" };

export default {
  title: () => "Points",
  async render(main, arg) {
    const tab = arg === "apps" ? "apps" : "history";
    const w = state.summary?.wallet || { balance: 0, pending: 0, canSpend: false };
    const pane = h("div", { class: "seg-pane" });
    fill(main, 
      h("div", { class: "card balance-card" },
        h("div", { class: `big ${w.balance <= 0 ? "neg" : ""}` }, fmtPts(w.balance), h("span", { class: "unit" }, " pts")),
        h("p", { class: "muted" }, reviewing() ? `${reviewing().name}'s points.` + (w.canSpend ? "" : " Their apps are locked.")
          : w.canSpend ? "Spendable in your paired apps." : "Your apps are locked until you earn more."),
        w.pending ? h("p", { class: "pending" }, `${fmtPts(w.pending)} awaiting review`) : null),
      adjustForm(),
      h("div", { class: "seg", role: "group", "aria-label": "Show" },
        ...[["history", "History"], ["apps", `Apps${state.summary?.counts.pairs ? ` (${state.summary.counts.pairs})` : ""}`]].map(([k, l]) =>
          h("button", { type: "button", "aria-pressed": String(tab === k), class: tab === k ? "on" : "",
            onclick: () => go("points", k === "apps" ? "apps" : null, { replace: true }) }, l))),
      pane);
    await (tab === "apps" ? apps(pane) : history(pane));
  },
};

function adjustForm() {
  const who = reviewing();
  const allowed = who || !state.account.hasPartner;
  if (!allowed) return null;
  const pts = h("input", { name: "points", type: "number", step: "any", placeholder: "+10 or −5", required: true, class: "pts", inputmode: "decimal", "aria-label": "Points" });
  const note = h("input", { name: "note", placeholder: "Why", required: true, "aria-label": "Why" });
  const f = h("form", { class: "card" }, h("h3", {}, who ? `Give ${who.name} a bonus or a fine` : "Adjust your points"),
    h("div", { class: "row" }, pts, note, h("button", { class: "primary" }, "Apply")));
  f.addEventListener("submit", run(async () => {
    await post(scoped("/api/ledger/adjust"), { points: Number(pts.value), note: note.value });
    f.reset();
    toast("Applied");
    await changed();
  }));
  return f;
}

async function history(pane) {
  const ul = h("ul", { class: "history" });
  const more = h("button", { type: "button", class: "ghost wide", hidden: true }, "Older");
  let before = null;
  const load = async () => {
    const es = await get("/api/ledger", { limit: 50, before });
    for (const e of es) {
      const what = e.app ? `${e.app.name}${e.item ? ": " + e.item : ""}` : e.task?.title || e.item || e.note;
      ul.append(h("li", {},
        h("div", {}, h("div", {}, what || KIND[e.kind]), h("div", { class: "when" },
          `${KIND[e.kind]} · ${fmtWhen(e.at)}${e.device ? " · " + e.device : ""}${e.note && what !== e.note ? " · " + e.note : ""}`)),
        h("div", { class: `amt ${e.points >= 0 ? "plus" : "minus"}` }, (e.points >= 0 ? "+" : "−") + fmtPts(Math.abs(e.points)))));
    }
    if (es.length) before = es[es.length - 1].id;
    more.hidden = es.length < 50;
    return es.length;
  };
  more.addEventListener("click", run(load));
  fill(pane, ul, more);
  if (!(await load())) fill(pane, empty("No points yet. Finish a task!"));
}

async function apps(pane) {
  const r = await get("/api/apps");
  const owner = isMine();
  const redraw = async () => { await changed(); await apps(pane); };
  const code = h("input", { name: "code", inputmode: "numeric", pattern: "[0-9 ]{6,7}", placeholder: "123456", required: true, "aria-label": "Pairing code" });
  const pairForm = h("form", { class: "row" }, code, h("button", { class: "primary" }, "Approve"));
  pairForm.addEventListener("submit", run(async () => {
    const a = await post("/api/apps/approve", { code: code.value });
    toast(`Paired ${a.name}`);
    await redraw();
  }));
  fill(pane, 
    owner ? h("div", { class: "card" }, h("h3", {}, "Pair an app"),
      h("p", { class: "muted" }, "An app shows a 6-digit code. Enter it here to let it spend your points."), pairForm,
      h("ul", { class: "plain" }, r.pending.map((p) => h("li", {},
        h("span", { class: "grow" }, `${p.name} is waiting with code `, h("b", {}, p.code)),
        h("button", { type: "button", class: "primary", onclick: run(async () => { await post("/api/apps/approve", { code: p.code }); toast(`Paired ${p.name}`); await redraw(); }) }, "Approve"),
        h("button", { type: "button", class: "ghost", onclick: run(async () => { await post("/api/apps/approve", { code: p.code, approve: false }); await redraw(); }) }, "Decline"))))) : null,
    r.apps.length ? h("ul", { class: "apps" }, r.apps.map((a) => h("li", {},
      h("div", { class: "grow" }, h("b", {}, a.name),
        h("div", { class: "muted small" }, `${fmtPts(a.spent)} pts spent · ` + (a.revoked ? "revoked" : a.lastSeen ? `last seen ${fmtWhen(a.lastSeen)}` : "never used"))),
      owner && !a.revoked ? h("button", { type: "button", class: "danger", onclick: run(async () => {
        if (!(await ask({ title: `Stop ${a.name} from spending your points?`, ok: "Revoke", danger: true }))) return;
        await del(`/api/apps/${a.id}`); await redraw();
      }) }, "Revoke") : null)))
      : empty("No apps yet. Add Bounty to an app with the bounty-integrate skill, then pair it here."));
}
