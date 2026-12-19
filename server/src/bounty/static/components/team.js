// Shared projects and the bounty board, in the web app.
//   teamPanel(p)     under a shared project's own tasks: who's in it, what's up for grabs (claim), everyone else's
//                    tasks in it (read-only: nobody edits anyone else's), and the offers waiting to be accepted
//   shareProject(p)  the owner shares their project with a member
//   newTeamTask(...) one dialog for a task "for the team": for me (a task), for anyone (a board post) or for
//                    someone (an offer they accept or not)
//   postRow(post)    a board post with its Claim / Withdraw button
// Every task still belongs to one member and pays into their wallet; see sharing.py and board.py.

import { del, get, post } from "../lib/api.js";
import { go } from "../lib/router.js";
import { changed, state } from "../lib/store.js";
import { ask, fmtPts, fmtWhen, fromLocalInput, h, icon, run, showModal, toast } from "../lib/ui.js";

const newKey = () => (crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`);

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
  const facts = [`${fmtPts(p.points)} pts`, p.penalty ? `−${fmtPts(p.penalty)} if missed` : null,
    p.due ? `due ${fmtWhen(p.due)}` : null, p.project ? `in ${p.project}` : null, mine ? "yours" : `from ${p.from}`,
    p.status !== "open" ? (p.status === "claimed" ? `claimed by ${p.claimer}` : p.status) : null];
  const btn = p.status !== "open" ? null : mine
    ? h("button", { type: "button", class: "ghost small", onclick: run(async () => {
      await post(`/api/board/${p.id}/withdraw`); toast("Withdrawn"); await changed();
    }) }, "Withdraw")
    : h("button", { type: "button", class: "primary small", onclick: run(async () => {
      const ok = await ask({ title: `Claim “${p.title}”?`, ok: "Claim",
        body: `It goes on your list for ${fmtPts(p.points)} points` + (p.penalty ? `, −${fmtPts(p.penalty)} if you miss it` : "")
          + ". Missing it counts like any of your tasks." });
      if (!ok) return;
      await post(`/api/board/${p.id}/claim`, {});
      toast("It's yours"); await changed();
    }) }, "Claim");
  return row(p.title, facts, btn, `post ${p.status}`);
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
  const who = h("select", { "aria-label": "For" },
    forAnyone ? h("option", { value: "anyone" }, "Anyone: put it up for grabs") : null,
    projectId ? h("option", { value: "me" }, "Me") : null,
    others.map((m) => h("option", { value: String(m.id) }, `${m.name} (they accept or not)`)));
  const dlg = h("dialog", { class: "ask quick-form", "aria-label": projectId ? "New task for the team" : "Post a bounty" }, h("form", { method: "dialog" },
    h("h3", {}, projectId ? "New task for the team" : "Post a bounty"),
    h("p", { class: "muted small" }, "Up for grabs: the first to claim it gets it. Given to someone: it's an offer they can take or leave."),
    h("div", { class: "fields" }, lab("For", who, "wide"), lab("Title", title, "wide"), lab("Points", points),
      lab("Penalty if missed", penalty), lab("Due", due), lab("Notes", notes, "wide")),
    h("div", { class: "row end" },
      h("button", { value: "cancel", class: "ghost", formnovalidate: true }, "Cancel"),
      h("button", { value: "ok", class: "primary" }, "Add"))));
  dlg.addEventListener("close", run(async () => {
    dlg.remove();
    if (dlg.returnValue !== "ok") return;
    const body = { title: title.value, points: Number(points.value), notes: notes.value, due: fromLocalInput(due.value) };
    if (penalty.value !== "") body.penalty = Number(penalty.value);
    if (projectId) body.projectId = projectId;
    if (who.value === "anyone") { await post("/api/board", { ...body, idem_key: newKey() }); toast("Up for grabs"); }
    else if (who.value === "me") { await post("/api/tasks", body); toast("Added"); }
    else { await post("/api/offers", { ...body, to: Number(who.value) }); toast("Offered"); }
    await changed();
  }));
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
      group("Up for grabs", v.posts.map(postRow), "The first to claim one gets it."),
      group("Everyone else's", others.map((t) => row(t.title, [t.member, `${fmtPts(t.points)} pts`,
        t.status === "open" ? (t.due ? `due ${fmtWhen(t.due)}` : null) : "done", t.overdue ? "overdue" : null], null,
        t.status === "open" ? "" : "done"))),
      group("Waiting to be accepted", v.offers.map((o) => row(o.title, [`for ${o.toName}`, `from ${o.from}`, `${fmtPts(o.points)} pts`]))));
  }).catch((e) => toast(e.message));
  return slot;
}
