// Settings › Calendar (feed links) and Settings › Data (export, import, backups, templates).

import { del, get, patch, post } from "../lib/api.js";
import { isAdmin } from "../lib/store.js";
import { add, ask, fill, fmtPts, fmtWhen, h, run, showOnce, toast } from "../lib/ui.js";
import { applyTemplate } from "../components/templates.js";


// --- calendar -----------------------------------------------------------------------------------------

const PRIVACY = [
  ["busy", "Busy only", "Every task shows as \"Busy\"."],
  ["title", "Titles", "Task titles, nothing else."],
  ["full", "Everything", "Titles, notes, points, project and tags."],
];

const privacySelect = (value, onchange) => h("select", { "aria-label": "What the calendar shows", onchange },
  PRIVACY.map(([v, l]) => h("option", { value: v, selected: v === value }, l)));

function feedUrl(f, base) {
  if (f.url) return f.url;
  return base ? base.replace(/\/$/, "") + f.path : `${location.protocol}//${location.hostname}:8778${f.path}`;
}

export async function calendar(el) {
  const draw = async () => {
    const { feeds, calendarUrl } = await get("/api/calendar/feeds");
    const address = h("input", { name: "calendarUrl", value: calendarUrl ?? "", placeholder: "https://nas.tailnet.ts.net:8443",
      autocomplete: "off", inputmode: "url" });
    const addrForm = h("form", { class: "fields" },
      h("label", { class: "field wide" }, h("span", {}, "Public address of the calendar port"), address),
      h("div", { class: "row wide" }, h("button", { class: "ghost" }, "Save address")));
    addrForm.addEventListener("submit", run(async () => {
      await patch("/api/settings", { calendarUrl: address.value.trim() });
      toast("Saved");
    }));

    const choice = privacySelect("title");
    const make = h("button", { type: "button", class: "primary", onclick: run(async () => {
      const f = await post("/api/calendar/feeds", { privacy: choice.value });
      showOnce({ title: "Your calendar link", text: feedUrl(f, calendarUrl),
        body: `Add it to your calendar as a subscription ("add calendar from URL"). It's shown only now; anyone with it sees what this feed shows.${f.url ? "" : " Set the public address above if this one isn't right."}` });
      await draw();
    }) }, "Make a feed link");

    const list = h("ul", { class: "plain" }, feeds.map((f) => h("li", {},
      h("span", { class: "grow" }, `Feed made ${fmtWhen(f.created)}`),
      privacySelect(f.privacy, run(async (e) => { await patch(`/api/calendar/feeds/${f.id}`, { privacy: e.target.value }); toast("Saved"); })),
      h("button", { type: "button", class: "ghost small", onclick: run(async () => {
        if (!(await ask({ title: "Make a new link?", body: "The old link stops working, so calendars using it stop updating.", ok: "New link" }))) return;
        const g = await post(`/api/calendar/feeds/${f.id}/regenerate`);
        showOnce({ title: "Your new calendar link", body: "It's shown only now.", text: feedUrl(g, calendarUrl) });
        await draw();
      }) }, "New link"),
      h("button", { type: "button", class: "danger small", onclick: run(async () => {
        if (!(await ask({ title: "Turn this feed off?", body: "Calendars using it stop updating.", ok: "Turn off", danger: true }))) return;
        await del(`/api/calendar/feeds/${f.id}`);
        await draw();
      }) }, "Revoke"))));

    fill(el,
      h("div", { class: "card" }, h("h3", {}, "Calendar feed"),
        h("p", { class: "muted" }, "Open tasks with a due time, as a calendar you subscribe to from Proton, Google or Apple Calendar. Finished tasks drop out. Calendars refresh on their own schedule, sometimes only every few hours."),
        h("p", { class: "muted small" }, "The feed is served on its own port (bounty serve --calendar-port 8778), the only part of Bounty to expose to the internet. See the README on Tailscale Funnel."),
        addrForm),
      h("div", { class: "card" }, h("h3", {}, "Links"),
        h("ul", { class: "plain muted small" }, PRIVACY.map(([, l, d]) => h("li", {}, `${l}: ${d}`))),
        h("div", { class: "row wrap mt" }, choice, make),
        feeds.length ? list : h("p", { class: "muted mt" }, "No feed links yet.")));
  };
  await draw();
}

// --- data ---------------------------------------------------------------------------------------------

function download(href) {
  const a = h("a", { href, download: "" });
  document.body.append(a);
  a.click();
  a.remove();
}

/** POST a file's text to /api/import. The body is the file itself; options go in the query. */
async function sendImport(text, params) {
  const q = new URLSearchParams(Object.entries(params).filter(([, v]) => v != null && v !== ""));
  const r = await fetch(`/api/import?${q}`, { method: "POST", credentials: "same-origin", cache: "no-store",
    headers: { "Content-Type": "text/plain" }, body: text });
  let data = null;
  try { data = await r.json(); } catch { /* empty */ }
  if (!r.ok) {
    let d = data?.detail ?? `Error ${r.status}`;
    if (Array.isArray(d)) d = d.map((x) => x.msg).join("; ");
    throw new Error(d);
  }
  return data;
}

const ACTION = { create: "task", inbox: "inbox", skip: "skip" };

function importCard() {
  const file = h("input", { type: "file", accept: ".csv,.json,text/csv,application/json", "aria-label": "File to import" });
  const pts = h("input", { type: "number", min: "0.01", step: "any", placeholder: "none: they go to the inbox", inputmode: "decimal" });
  const project = h("input", { placeholder: "the file's name", autocomplete: "off" });
  const preview = h("div", { "aria-live": "polite" });
  let text = null, name = null;

  const params = (dryRun) => ({ defaultPoints: pts.value, project: project.value.trim(), filename: name, dryRun });
  const show = (r) => fill(preview,
    h("p", {}, `${r.dryRun ? "Would import" : "Imported"}: ${r.created} task${r.created === 1 ? "" : "s"}, ${r.inboxed} to the inbox, ${r.skipped} skipped.`),
    r.warnings.length ? h("ul", { class: "plain muted small" }, r.warnings.map((w) => h("li", {}, w))) : null,
    h("ul", { class: "plain small" }, r.items.slice(0, 100).map((i) => h("li", {},
      h("span", { class: "muted" }, ACTION[i.action]), h("span", { class: "grow" }, i.title),
      i.points ? h("span", {}, `${fmtPts(i.points)} pts`) : null,
      i.reason ? h("span", { class: "muted" }, i.reason) : null))),
    r.items.length > 100 ? h("p", { class: "muted small" }, `and ${r.items.length - 100} more`) : null,
    r.dryRun && (r.created || r.inboxed) ? h("button", { type: "button", class: "primary", onclick: run(async () => {
      const done = await sendImport(text, params(false));
      show(done);
      toast(`Imported ${done.created} tasks and ${done.inboxed} inbox items`);
    }) }, "Import") : null);

  const go = run(async () => {
    const f = file.files?.[0];
    if (!f) { file.focus(); throw new Error("Choose a file first."); }
    text = await f.text();
    name = f.name;
    show(await sendImport(text, params(true)));
  });
  return h("div", { class: "card" }, h("h3", {}, "Import"),
    h("p", { class: "muted" }, "A Todoist project exported as CSV, or a Bounty JSON export (its open tasks and inbox). Importing the same file again adds nothing twice, and nothing touches your points."),
    h("div", { class: "fields" },
      h("label", { class: "field wide" }, h("span", {}, "File"), file),
      h("label", { class: "field" }, h("span", {}, "Points for tasks that don't say"), pts),
      h("label", { class: "field" }, h("span", {}, "Project (Todoist)"), project),
      h("div", { class: "row wide" }, h("button", { type: "button", class: "ghost", onclick: go }, "Preview"))),
    preview);
}

async function backupsCard() {
  const list = h("ul", { class: "plain small" });
  const draw = async () => {
    const bs = await get("/api/backups");
    fill(list, bs.length ? bs.map((b) => h("li", {}, h("span", { class: "grow" }, b.name),
      h("span", { class: "muted" }, `${Math.max(1, Math.round(b.size / 1024))} KB`)))
      : h("li", { class: "muted" }, "None yet. One is made each day."));
  };
  await draw();
  return h("div", { class: "card" }, h("h3", {}, "Backups"),
    h("p", { class: "muted" }, "A copy of the database is made each day in the backups folder next to it; the newest 14 are kept."),
    list,
    h("button", { type: "button", class: "ghost mt", onclick: run(async () => {
      const b = await post("/api/backup");
      toast(`Backed up: ${b.name}`);
      await draw();
    }) }, "Back up now"));
}

// Any member: get your own open tasks and inbox back from a backup (your data only; finished tasks and points stay
// as they are). A preview first, then the import.
async function myBackupsCard() {
  const bs = await get("/api/backups/mine");
  const out = h("div", { "aria-live": "polite" });
  const pick = h("select", { "aria-label": "Backup" }, bs.map((b) => h("option", { value: b.name }, fmtWhen(b.created))));
  const restore = async (dryRun) => {
    const r = await fetch(`/api/backups/${encodeURIComponent(pick.value)}/export`, { credentials: "same-origin", cache: "no-store" });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || `Error ${r.status}`);
    return sendImport(await r.text(), { format: "bounty", filename: pick.value, dryRun });
  };
  return h("div", { class: "card" }, h("h3", {}, "Get tasks back from a backup"),
    h("p", { class: "muted" }, "Lost or deleted something? Your open tasks and inbox items from a day's backup come back. Only your own; anything still here is skipped, and your points don't change."),
    bs.length ? h("div", { class: "row wrap" }, pick, h("button", { type: "button", class: "ghost", onclick: run(async () => {
      const r = await restore(true);
      fill(out, h("p", {}, `${r.created} task${r.created === 1 ? "" : "s"} and ${r.inboxed} inbox item${r.inboxed === 1 ? "" : "s"} would come back.`),
        h("ul", { class: "plain small" }, r.items.filter((i) => i.action !== "skip").slice(0, 50).map((i) => h("li", {}, i.title))),
        r.created || r.inboxed ? h("button", { type: "button", class: "primary", onclick: run(async () => {
          const done = await restore(false);
          fill(out, h("p", {}, `Brought back ${done.created} tasks and ${done.inboxed} inbox items.`));
          toast("Brought back");
        }) }, "Bring them back") : null);
    }) }, "Preview")) : h("p", { class: "muted small" }, "No backups yet. One is made each day."),
    out);
}

async function templatesCard() {
  const list = h("ul", { class: "plain" });
  const draw = async () => {
    const ts = await get("/api/templates");
    fill(list, ts.length ? ts.map((t) => h("li", {},
      h("span", { class: "grow" }, `${t.name} · ${t.count} task${t.count === 1 ? "" : "s"}`),
      h("button", { type: "button", class: "ghost small", onclick: run(() => applyTemplate(t)) }, "Apply"),
      h("button", { type: "button", class: "danger small", onclick: run(async () => {
        if (!(await ask({ title: `Delete the template ${t.name}?`, ok: "Delete", danger: true }))) return;
        await del(`/api/templates/${t.id}`);
        await draw();
      }) }, "Delete")))
      : h("li", { class: "muted" }, "None yet. Open a project and choose \"Save as template\"."));
  };
  await draw();
  return h("div", { class: "card" }, h("h3", {}, "Templates"), list);
}

export async function data(el) {
  fill(el,
    h("div", { class: "card" }, h("h3", {}, "Export"),
      h("p", { class: "muted" }, "Everything (tasks, points history, inbox, offers, templates, streaks and settings without secrets) as JSON, or your tasks as a spreadsheet."),
      h("div", { class: "row wrap" },
        h("button", { type: "button", class: "ghost", onclick: () => download("/api/export?format=json") }, "Download JSON"),
        h("button", { type: "button", class: "ghost", onclick: () => download("/api/export?format=csv") }, "Download CSV"))),
    importCard());
  add(el, await templatesCard(), await myBackupsCard(), isAdmin() ? await backupsCard() : null);
}
