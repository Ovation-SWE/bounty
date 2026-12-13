// Templates from the task lists: "Save as template" on a project, "Apply template", and "Share a template" (a member
// who added you, or shares a project with you, gets their own copy; nothing lands on their list until they apply it).

import { get, post } from "../lib/api.js";
import { changed, state } from "../lib/store.js";
import { ask, h, run, showModal, toast } from "../lib/ui.js";

const newKey = () => (crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`);

/** Create a template's tasks now (into `project` when given). Retry-safe: one key per click. */
export async function applyTemplate(t, project = null) {
  const where = project ? ` in ${project}` : "";
  if (!(await ask({ title: `Apply ${t.name}?`, body: `Adds its ${t.count} task${t.count === 1 ? "" : "s"}${where}, due relative to now.`, ok: "Add tasks" }))) return;
  const r = await post(`/api/templates/${t.id}/apply`, { project, idem_key: newKey() });
  toast(`Added ${r.tasks.length} task${r.tasks.length === 1 ? "" : "s"}`);
  await changed();
}

/** Give a member a copy of one of your templates. */
async function shareTemplate() {
  const ts = await get("/api/templates");
  if (!ts.length) throw new Error("No templates yet. Save one first.");
  const t = await pick(ts, "Share a template");
  if (!t) return;
  const ms = (await get("/api/members")).filter((m) => m.id !== state.me.id && (m.canOffer || m.connected));
  if (!ms.length) throw new Error("Nobody to share with yet: a member has to add you first (Settings › People).");
  const to = await ask({ title: `Share ${t.name}`, input: "Member", options: ms.map((m) => [m.id, m.name]), ok: "Share",
    body: "They get their own copy. Nothing is added to their list until they apply it." });
  if (!to) return;
  const r = await post(`/api/templates/${t.id}/share`, { to: Number(to) });
  toast(`Sent ${r.to.name} a copy`);
}

/** A <dialog> to choose one template. Resolves to it, or null. */
function pick(ts, title = "Apply a template") {
  return new Promise((resolve) => {
    const sel = h("select", { "aria-label": "Template" }, ts.map((t) => h("option", { value: String(t.id) }, `${t.name} (${t.count})`)));
    const dlg = h("dialog", { class: "ask", "aria-label": title }, h("form", { method: "dialog" },
      h("h3", {}, title), sel,
      h("div", { class: "row end" },
        h("button", { value: "cancel", class: "ghost", formnovalidate: true }, "Cancel"),
        h("button", { value: "ok", class: "primary" }, "Next"))));
    dlg.addEventListener("close", () => {
      const ok = dlg.returnValue === "ok";
      dlg.remove();
      resolve(ok ? ts.find((t) => String(t.id) === sel.value) : null);
    });
    showModal(dlg);
    sel.focus();
  });
}

/** Buttons for a project's list. */
export function templateBar(project) {
  return h("div", { class: "row wrap end" },
    h("button", { type: "button", class: "ghost small", onclick: run(async () => {
      const name = await ask({ title: "Save as template", body: "Saves this project's open tasks, with due times kept relative to now.", input: "Template name", value: project, ok: "Save" });
      if (!name) return;
      try {
        await post("/api/templates", { name, project });
      } catch (e) {
        if (!/already/.test(e.message) || !(await ask({ title: `Replace the template ${name}?`, ok: "Replace", danger: true }))) throw e;
        await post("/api/templates", { name, project, replace: true });
      }
      toast(`Saved the template ${name}`);
    }) }, "Save as template"),
    h("button", { type: "button", class: "ghost small", onclick: run(async () => {
      const ts = await get("/api/templates");
      if (!ts.length) throw new Error("No templates yet. Save one first.");
      const t = await pick(ts);
      if (t) await applyTemplate(t, project);
    }) }, "Apply template"),
    h("button", { type: "button", class: "ghost small", onclick: run(shareTemplate) }, "Share a template"));
}
