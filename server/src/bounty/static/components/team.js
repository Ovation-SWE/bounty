// Shared projects and the bounty board, in the web app.
//   teamPanel(p)     under a shared project's own tasks: who's in it, what's up for grabs (claim), everyone else's
//                    tasks in it (read-only: nobody edits anyone else's), and the offers waiting to be accepted
//   shareProject(p)  the owner shares their project with a member
//   newTeamTask(...) one dialog for a task "for the team": for me (a task), for anyone (a board post) or for
//                    someone (an offer they accept or not)
//   postRow(post)    a board post with its Claim / Withdraw button. A post can take several claims (`slots`, 0: no
//                    limit) and the same person may claim it again (`perPerson`, 0: no limit) once they finished
//                    the last one; the server says why not (`why`)
// Every task still belongs to one member and pays into their wallet; see sharing.py and board.py.

import { del, get, post } from "../lib/api.js";
import { go } from "../lib/router.js";
import { changed, state } from "../lib/store.js";
import { newKey } from "../lib/people.js";
import { ask, fmtPts, fmtWhen, fromLocalInput, h, icon, run, showModal, toast } from "../lib/ui.js";


/** A plain row: title and a line of facts, maybe a button. */
function row(title, facts, action = null, cls = "") {
  return h("li", { class: `task ${cls}` },
    h("div", { class: "body" }, h("span", { class: "title" }, title),
      h("div", { class: "meta" }, h("span", {}, facts.filter(Boolean).join(" · ")))),
    action);
}

function group(title, rows, hint = null) {
  if (!rows.length) return null;
  return h("section", { class: "group" },
    h("div", { class: "group-head" }, h("h2", {}, title), h("span", { class: "count" }, rows.length)),
    hint ? h("p", { class: "muted small" }, hint) : null,
    h("ul", { class: "tasks" }, rows));
}

/** A board post, with Claim (anyone who may see it) or Withdraw (its poster). */
export function postRow(p) {
  const mine = p.fromUserId === state.me.id;
  const multi = p.slots !== 1 || p.perPerson !== 1;
  const facts = [`${fmtPts(p.points)} pts`, p.penalty ? `−${fmtPts(p.penalty)} if missed` : null,
    p.due ? `due ${fmtWhen(p.due)}` : null, p.project ? `in ${p.project}` : null, mine ? "yours" : `from ${p.from}`,
    multi ? claimsText(p) : null,
    multi && p.claimers?.length ? `claimed by ${p.claimers.join(", ")}` : null,
    !mine && p.myClaims ? `you claimed it ${p.myClaims === 1 ? "once" : `${p.myClaims} times`}` : null,
    p.status !== "open" ? (p.status === "claimed" ? (multi ? "all taken" : `claimed by ${p.claimer}`) : p.status) : null,
    !mine && p.status === "open" && p.canClaim === false && p.why ? p.why : null];
  const left = p.slots ? p.slots - (p.claimCount || 0) : null;
  const btn = p.status !== "open" ? null : mine
    ? h("button", { type: "button", class: "ghost small", onclick: run(async () => {
      await post(`/api/board/${p.id}/withdraw`); toast("Withdrawn"); await changed();
    }) }, "Withdraw")
    : p.canClaim === false ? null
    : h("button", { type: "button", class: "primary small", onclick: run(async () => {
      const ok = await ask({ title: `Claim “${p.title}”?`, ok: "Claim",
        body: `It goes on your list for ${fmtPts(p.points)} points` + (p.penalty ? `, −${fmtPts(p.penalty)} if you miss it` : "")
          + ". Missing it counts like any of your tasks."
          + (left != null && multi ? ` ${left} of ${p.slots} left.` : "") });
      if (!ok) return;
      await post(`/api/board/${p.id}/claim`, {});
      toast("It's yours"); await changed();
    }) }, p.myClaims ? "Claim again" : "Claim");
  return row(p.title, facts, btn, `post ${p.status}`);
}

/** "2 of 5 claimed · up to 3 each" */
function claimsText(p) {
  const n = p.claimCount || 0;
  const slots = p.slots ? `${n} of ${p.slots} claimed` : `claimed ${n === 1 ? "once" : `${n} times`}, no limit`;
  const each = p.perPerson === 1 ? "once each" : p.perPerson ? `up to ${p.perPerson} times each` : "as often as you like";
  return `${slots} · ${each}`;
}

/** How many can claim a post, and how often each: the controls, and what they read as {slots, perPerson}. */
function claimControls() {
  const lab = (l, i) => h("label", { class: "field" }, h("span", {}, l), i);
  const who = h("select", { "aria-label": "Claims" },
    h("option", { value: "one" }, "One person (the first to claim it)"),
    h("option", { value: "many" }, "Several people"),
    h("option", { value: "open" }, "Anyone, any number of times"));
  const slots = h("input", { type: "number", min: "1", max: "1000", step: "1", value: "3", inputmode: "numeric", "aria-label": "How many claims" });
  const again = h("select", { "aria-label": "Each person may claim it" },
    h("option", { value: "1" }, "Once each"), h("option", { value: "0" }, "Again after finishing, no limit"));
  const extra = h("div", { class: "post-slots", hidden: true }, lab("Claims in all", slots), lab("Each person", again));
  const sync = () => {
    extra.hidden = who.value === "one";
    slots.closest("label").hidden = who.value !== "many";
  };
  who.addEventListener("change", sync);
  sync();
  return {
    el: h("div", { class: "wide" }, lab("Who can claim it", who), extra),
    values() {
      if (who.value === "one") return { slots: 1, perPerson: 1 };
      if (who.value === "open") return { slots: 0, perPerson: 0 };
      const n = Math.round(Number(slots.value));
      if (!(n >= 1 && n <= 1000)) throw new Error("Claims in all: a number from 1 to 1000.");
      return { slots: n, perPerson: Number(again.value) };
    },
  };
}

/** The owner shares their project with another member. */
export async function shareProject(p, people = []) {
  const ms = (await get("/api/members")).filter((m) => m.id !== state.me.id && !people.some((x) => x.id === m.id));
  if (!ms.length) throw new Error("Everyone here is in it already.");
  const who = await ask({ title: `Share ${p.name}`, input: "Member", options: ms.map((m) => [m.id, m.name]), ok: "Share",
    body: "They'll see this project and everyone's tasks in it (not ones labelled #private), add their own, and take what's up for grabs. Each task stays its member's, with their own points." });
  if (!who) return;
  await post(`/api/projects/${p.id}/members`, { member: Number(who) });
  toast("Shared");
  await changed();
}

/** A dialog for a new task for the team. `projectId`: a shared project (else the board for your contacts).
 *  `people`: who else can be given it ([{id, name}]). */
export function newTeamTask({ projectId = null, people = [], forAnyone = true } = {}) {
  const lab = (l, i, cls = "") => h("label", { class: `field ${cls}` }, h("span", {}, l), i);
  const title = h("input", { required: true, autocomplete: "off" });
  const points = h("input", { type: "number", min: "0.01", step: "any", required: true, inputmode: "decimal" });
  const penalty = h("input", { type: "number", min: "0", step: "any", placeholder: "none", inputmode: "decimal" });
  const due = h("input", { type: "datetime-local" });
  const notes = h("textarea", { rows: 2 });
  const others = people.filter((m) => m.id !== state.me.id);
  const claims = claimControls();
  const who = h("select", { "aria-label": "For" },
    forAnyone ? h("option", { value: "anyone" }, "Anyone: put it up for grabs") : null,
    projectId ? h("option", { value: "me" }, "Me") : null,
    others.map((m) => h("option", { value: String(m.id) }, `${m.name} (they accept or not)`)));
  const dlg = h("dialog", { class: "ask quick-form", "aria-label": projectId ? "New task for the team" : "Post a bounty" }, h("form", { method: "dialog" },
    h("h3", {}, projectId ? "New task for the team" : "Post a bounty"),
    h("p", { class: "muted small" }, "Up for grabs: the first to claim it gets it, or several people, or the same person again"
      + " once they finished it. Given to someone: it's an offer they can take or leave."),
    h("div", { class: "fields" }, lab("For", who, "wide"), claims.el, lab("Title", title, "wide"), lab("Points", points),
      lab("Penalty if missed", penalty), lab("Due", due), lab("Notes", notes, "wide")),
    h("div", { class: "row end" },
      h("button", { value: "cancel", class: "ghost", formnovalidate: true }, "Cancel"),
      h("button", { value: "ok", class: "primary" }, "Add"))));
  const syncWho = () => { claims.el.hidden = who.value !== "anyone"; };
  who.addEventListener("change", syncWho);
  let picked = {};
  // Check the claim counts before the dialog closes, so a bad number keeps what was typed.
  dlg.querySelector("form").addEventListener("submit", (e) => {
    if (e.submitter?.value !== "ok" || who.value !== "anyone") return;
    try { picked = claims.values(); } catch (err) { e.preventDefault(); toast(err.message); }
  });
  dlg.addEventListener("close", run(async () => {
    dlg.remove();
    if (dlg.returnValue !== "ok") return;
    const body = { title: title.value, points: Number(points.value), notes: notes.value, due: fromLocalInput(due.value) };
    if (penalty.value !== "") body.penalty = Number(penalty.value);
    if (projectId) body.projectId = projectId;
    if (who.value === "anyone") { await post("/api/board", { ...body, ...picked, idem_key: newKey() }); toast("Up for grabs"); }
    else if (who.value === "me") { await post("/api/tasks", body); toast("Added"); }
    else { await post("/api/offers", { ...body, to: Number(who.value) }); toast("Offered"); }
    await changed();
  }));
  syncWho();
  showModal(dlg);
  title.focus();
}

/** Under a shared project's own tasks. Loads its own data. */
export function teamPanel(p) {
  const slot = h("div", { class: "team" });
  get(`/api/projects/${p.id}/shared`).then((v) => {
    const owner = v.project.mine;
    const chips = v.people.map((m) => h("span", { class: "chip static" }, m.name + (m.owner ? " (owner)" : ""),
      owner && !m.owner ? h("button", { type: "button", class: "icon-btn", "aria-label": `Remove ${m.name}`, onclick: run(async () => {
        if (!(await ask({ title: `Stop sharing with ${m.name}?`, body: "Their tasks in it stay theirs, with no project.", ok: "Remove", danger: true }))) return;
        await del(`/api/projects/${p.id}/members/${m.id}`); await changed();
      }) }, icon("close", "ico sm")) : null));
    const others = v.tasks.filter((t) => !t.mine);
    slot.replaceChildren(
      h("section", { class: "group" },
        h("div", { class: "group-head" }, h("h2", {}, "Shared with"), h("span", { class: "spacer" }),
          h("button", { type: "button", class: "primary small", onclick: () => newTeamTask({ projectId: p.id, people: v.people }) },
            icon("plus", "ico sm"), " Task for the team"),
          owner ? h("button", { type: "button", class: "ghost small", onclick: run(() => shareProject(p, v.people)) }, "Share") : null,
          !owner ? h("button", { type: "button", class: "ghost small", onclick: run(async () => {
            if (!(await ask({ title: `Leave ${p.name}?`, body: "Your tasks in it stay yours, with no project.", ok: "Leave", danger: true }))) return;
            await del(`/api/projects/${p.id}/members/${state.me.id}`); await changed(); go("browse", null, { replace: true });
          }) }, "Leave") : null),
        h("div", { class: "row wrap tight" }, chips),
        h("p", { class: "muted small" }, "Everyone keeps their own tasks and points. Nobody can change anyone else's.")),
      group("Up for grabs", v.posts.map(postRow), "Claim one and it's on your list. Some can be claimed by several people, or again."),
      group("Everyone else's", others.map((t) => row(t.title, [t.member, `${fmtPts(t.points)} pts`,
        t.status === "open" ? (t.due ? `due ${fmtWhen(t.due)}` : null) : "done", t.overdue ? "overdue" : null], null,
        t.status === "open" ? "" : "done"))),
      group("Waiting to be accepted", v.offers.map((o) => row(o.title, [`for ${o.toName}`, `from ${o.from}`, `${fmtPts(o.points)} pts`]))));
  }).catch((e) => toast(e.message));
  return slot;
}
