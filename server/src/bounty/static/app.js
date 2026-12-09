// Bounty web app. Plain modules, no build step. All user text goes through textContent (h()).

const $ = (s) => document.querySelector(s);
const state = { me: null, hasPartner: false, filter: { project: null, tag: null }, historyBefore: null, tasks: [] };

// --- helpers ---------------------------------------------------------------------------------------

function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "class") el.className = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) if (kid != null && kid !== false) el.append(kid);
  return el;
}

async function api(method, path, body) {
  const r = await fetch(path, {
    method, credentials: "same-origin",
    headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  let data = null;
  try { data = await r.json(); } catch { /* empty */ }
  if (r.status === 401 && !path.startsWith("/api/login") && !path.startsWith("/api/setup")) {
    showAuth();
    throw new Error("Please log in.");
  }
  if (!r.ok) {
    let d = data?.detail ?? `Error ${r.status}`;
    if (Array.isArray(d)) d = d.map((x) => x.msg).join("; ");
    throw new Error(d);
  }
  return data;
}

let toastTimer;
function toast(msg, action) {
  const t = $("#toast");
  t.replaceChildren(h("span", {}, msg), action ? h("button", { onclick: () => { t.hidden = true; action.run(); } }, action.label) : null);
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.hidden = true; }, action ? 6000 : 3200);
}

const run = (fn) => async (e) => {
  e?.preventDefault?.();
  try { await fn(e); } catch (err) { toast(err.message); }
};

const fmtPts = (n) => (Math.round(n * 100) / 100).toLocaleString(undefined, { maximumFractionDigits: 2 });
function fmtWhen(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  const now = new Date();
  const day = 86400000;
  const startOf = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const diff = Math.round((startOf(d) - startOf(now)) / day);
  const time = d.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
  if (diff === 0) return `today ${time}`;
  if (diff === 1) return `tomorrow ${time}`;
  if (diff === -1) return `yesterday ${time}`;
  return d.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" }) + ` ${time}`;
}
const toLocalInput = (iso) => {
  if (!iso) return "";
  const d = new Date(iso);
  const pad = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
};
const fromLocalInput = (v) => (v ? new Date(v).toISOString() : null);
const repeatText = (r) => {
  if (!r) return "";
  if (r === "daily") return "daily";
  const [k, a] = r.split(":");
  if (k === "every") return `every ${a} days`;
  if (k === "weekly") return `weekly ${a.split(",").map((d) => d[0] + d[1].toLowerCase()).join(" ")}`;
  return `monthly on the ${a}`;
};

// --- auth ------------------------------------------------------------------------------------------

let authMode = "login";
async function showAuth() {
  $("#main").hidden = true;
  $("#auth").hidden = false;
  const hello = await fetch("/api/hello").then((r) => r.json()).catch(() => ({}));
  authMode = hello.needsSetup ? "setup" : "login";
  $("#authHint").textContent = hello.needsSetup
    ? "Welcome. Create the owner account: you'll earn and spend the points."
    : "Log in to your Bounty.";
  $("#authBtn").textContent = hello.needsSetup ? "Create account" : "Log in";
  $("#authForm [name=password]").autocomplete = hello.needsSetup ? "new-password" : "current-password";
}

$("#authForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = new FormData(e.target);
  try {
    await api("POST", authMode === "setup" ? "/api/setup" : "/api/login",
      { name: f.get("name"), password: f.get("password"), ...(authMode === "login" ? { label: "web" } : {}) });
    $("#authErr").textContent = "";
    e.target.reset();
    await start();
  } catch (err) {
    $("#authErr").textContent = err.message;
  }
});

$("#logout").addEventListener("click", run(async () => {
  await api("POST", "/api/logout");
  await showAuth();
}));

// --- views -----------------------------------------------------------------------------------------

function showView(name) {
  for (const b of document.querySelectorAll("#tabs button")) b.classList.toggle("on", b.dataset.view === name);
  for (const s of document.querySelectorAll("main > section")) s.hidden = s.id !== `view-${name}`;
  if (location.hash.slice(1).split("-")[0] !== name) history.replaceState(null, "", `#${name}`);
  ({ tasks: loadTasks, offers: loadOffers, review: loadReview, history: () => loadHistory(true), apps: loadApps, settings: loadSettings })[name]?.();
}
$("#tabs").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-view]");
  if (b) showView(b.dataset.view);
});

async function refreshWallet() {
  const w = await api("GET", "/api/wallet");
  const b = $("#balance");
  b.textContent = fmtPts(w.balance);
  b.classList.toggle("neg", w.balance <= 0);
  $("#wallet").title = w.canSpend ? "Your points" : "Out of points: your apps are locked until you earn more";
  const p = $("#pendingPts");
  p.hidden = !w.pending;
  p.textContent = `${fmtPts(w.pending)} under review`;
}

// --- tasks -----------------------------------------------------------------------------------------

function taskItem(t, { review = false } = {}) {
  const isOwner = state.me.role === "owner";
  const meta = h("div", { class: "meta" },
    t.due ? h("span", { class: t.overdue ? "late" : "" }, (t.overdue ? "overdue " : "due ") + fmtWhen(t.due)) : null,
    t.due && t.penalty && t.status === "open" ? h("span", {}, `−${fmtPts(t.penalty)} if missed`) : null,
    t.repeat ? h("span", {}, `↻ ${repeatText(t.repeat)}`) : null,
    t.offeredBy ? h("span", {}, `from ${t.offeredBy}`) : null,
    t.project ? h("span", {}, `@${t.project}`) : null,
    ...t.tags.map((x) => h("span", {}, `#${x}`)),
    t.status === "done" ? h("span", { class: "status done" }, "awaiting review") : null,
    t.status === "rejected" ? h("span", { class: "status rejected" }, "rejected") : null,
    t.status === "approved" && t.reviewedAt && state.hasPartner ? h("span", { class: "status" }, "approved") : null,
  );
  const canCheck = isOwner && t.status === "open";
  const canUndo = isOwner && (t.status === "done" || (t.status === "approved" && !state.hasPartner));
  const check = h("button", {
    class: "check", "aria-label": canCheck ? `Finish ${t.title}` : canUndo ? `Undo ${t.title}` : t.status,
    disabled: !(canCheck || canUndo) || review,
    onclick: run(async () => {
      if (canCheck) {
        const r = await api("POST", `/api/tasks/${t.id}/done`);
        toast(`+${fmtPts(t.points)} points` + (r.task.status === "done" ? ", pending your partner's review" : ""),
          { label: "Undo", run: run(async () => { await api("POST", `/api/tasks/${t.id}/undo`); await reload(); }) });
      } else {
        await api("POST", `/api/tasks/${t.id}/undo`);
        toast(`Undone: −${fmtPts(t.points)} points`);
      }
      await reload();
    }),
  });
  const body = h("div", { class: "body" },
    h("div", { class: "title" }, t.title), meta,
    t.notes ? h("div", { class: "notes" }, t.notes) : null,
    t.reviewNote ? h("div", { class: "notes" }, `Partner: ${t.reviewNote}`) : null);
  if (review) {
    const note = h("input", { placeholder: "Note (optional)" });
    body.append(h("div", { class: "actions" }, note,
      h("button", { class: "primary", onclick: run(async () => {
        await api("POST", `/api/tasks/${t.id}/approve`, { note: note.value });
        toast("Approved"); await loadReview(); await refreshWallet();
      }) }, "Approve"),
      h("button", { class: "danger", onclick: run(async () => {
        if (!confirm(`Reject "${t.title}" and take back ${fmtPts(t.points)} points?`)) return;
        await api("POST", `/api/tasks/${t.id}/reject`, { note: note.value });
        toast("Rejected: points taken back"); await loadReview(); await refreshWallet();
      }) }, "Reject")));
  }
  const li = h("li", { class: `task ${t.status}${t.overdue ? " overdue" : ""}`, id: `task-${t.id}` }, check, body,
    h("span", { class: "reward" }, `${fmtPts(t.points)}`));
  if (t.status === "open" && !review) {
    body.style.cursor = "pointer";
    body.addEventListener("click", () => editTask(t));
  }
  return li;
}

// --- inbox: capture now, points later ---------------------------------------------------------------

async function loadInbox() {
  const owner = state.me.role === "owner";
  $("#captureForm").hidden = !owner;
  const items = owner ? await api("GET", "/api/capture") : [];
  const ul = $("#inboxList");
  ul.hidden = !items.length;
  ul.replaceChildren(...items.map((i) => {
    const pts = h("input", { type: "number", min: "0.01", step: "any", placeholder: "pts", class: "pts", "aria-label": `Points for ${i.text}` });
    const file = run(async () => {
      if (!pts.value) { pts.focus(); throw new Error("Set the points first."); }
      await api("POST", `/api/capture/${i.id}/file`, { points: Number(pts.value) });
      await reload();
    });
    pts.addEventListener("keydown", (e) => { if (e.key === "Enter") file(e); });
    return h("li", { class: "task inbox" }, h("span", {}),
      h("div", { class: "body" }, h("div", { class: "title" }, i.text),
        h("div", { class: "actions" }, pts, h("button", { class: "primary", onclick: file }, "Add"),
          h("button", { class: "ghost", onclick: run(async () => { await api("DELETE", `/api/capture/${i.id}`); await loadInbox(); }) }, "Discard"))));
  }));
}

// What the server makes of the line, shown while typing. The server does the reading, so the web app,
// the CLI and Android always agree.
function previewText(r) {
  const bits = [];
  if (r.points != null) bits.push(`${fmtPts(r.points)} pts`);
  if (r.penalty != null) bits.push(`−${fmtPts(r.penalty)} if missed`);
  if (r.due) bits.push(`due ${fmtWhen(r.due)}`);
  if (r.repeat) bits.push(`↻ ${repeatText(r.repeat)}`);
  if (r.project) bits.push(`@${r.project}`);
  bits.push(...r.tags.map((t) => `#${t}`));
  if (!bits.length) return "";
  return (r.title ? `“${r.title}”: ` : "") + bits.join(" · ") + (r.points == null ? " · waits in your inbox until you set points" : "");
}
let previewTimer, previewSeq = 0;
$("#captureInput").addEventListener("input", () => {
  clearTimeout(previewTimer);
  const text = $("#captureInput").value.trim();
  if (!text) { $("#capturePreview").textContent = ""; return; }
  previewTimer = setTimeout(async () => {
    const seq = ++previewSeq;
    try {
      const r = await api("POST", "/api/parse", { text });
      if (seq === previewSeq) $("#capturePreview").textContent = previewText(r);
    } catch { /* the preview is a nicety */ }
  }, 250);
});

$("#captureForm").addEventListener("submit", run(async (e) => {
  const input = $("#captureInput");
  const text = input.value.trim();
  if (!text) return;
  input.value = "";
  clearTimeout(previewTimer);
  previewSeq++;
  $("#capturePreview").textContent = "";
  let r;
  try {
    r = await api("POST", "/api/capture", { text, idem_key: crypto.randomUUID() });
  } catch (err) {
    input.value = text; // keep what was typed
    throw err;
  }
  if (r.task) {
    toast(`Added: ${r.task.title} · ${fmtPts(r.task.points)} pts`);
    await reload();
  } else {
    await loadInbox();
  }
}));

async function loadTasks() {
  loadStreaks().catch(() => {});
  loadInbox().catch((e) => toast(e.message));
  const [active, finished, facets] = await Promise.all([
    api("GET", "/api/tasks?status=active"),
    api("GET", "/api/tasks?" + new URLSearchParams({ status: "approved" })),
    api("GET", "/api/facets"),
  ]);
  const rejected = await api("GET", "/api/tasks?status=rejected");
  state.tasks = active;
  const { project, tag } = state.filter;
  const keep = (t) => (!project || t.project === project) && (!tag || t.tags.includes(tag));

  const filters = $("#filters");
  filters.replaceChildren();
  const chip = (label, on, fn) => h("button", { class: `chip${on ? " on" : ""}`, onclick: fn }, label);
  if (facets.projects.length || facets.tags.length) {
    filters.append(chip("All", !project && !tag, () => { state.filter = { project: null, tag: null }; loadTasks(); }));
    for (const p of facets.projects) filters.append(chip(`@${p}`, project === p, () => { state.filter.project = project === p ? null : p; loadTasks(); }));
    for (const t of facets.tags) filters.append(chip(`#${t}`, tag === t, () => { state.filter.tag = tag === t ? null : t; loadTasks(); }));
  }
  $("#projectList").replaceChildren(...facets.projects.map((p) => h("option", { value: p })));

  const list = active.filter(keep);
  $("#taskList").replaceChildren(...(list.length ? list.map((t) => taskItem(t))
    : [h("li", { class: "empty" }, state.me.role === "owner" ? "Nothing to do. Add a task and set its bounty." : "No open tasks.")]));
  const done = [...finished, ...rejected].filter(keep)
    .sort((a, b) => (b.doneAt || "").localeCompare(a.doneAt || "")).slice(0, 50);
  $("#doneSection").hidden = !done.length;
  $("#doneList").replaceChildren(...done.map((t) => taskItem(t)));
}

// --- streaks -----------------------------------------------------------------------------------------

const DOT = { hit: ["●", "on time"], late: ["◐", "late"], miss: ["○", "missed"], rejected: ["✕", "rejected"] };
async function loadStreaks() {
  const ss = await api("GET", "/api/streaks");
  for (const box of document.querySelectorAll(".streaks")) {
    box.hidden = !ss.length;
    box.querySelector(".streak-list").replaceChildren(...ss.map((s) => h("li", { class: "streak" },
      h("div", { class: "body" }, h("div", { class: "title" }, s.title),
        h("div", { class: "meta" },
          s.repeat ? h("span", {}, `↻ ${repeatText(s.repeat)}`) : null,
          s.recent.of ? h("span", {}, `${s.recent.hits} of the last ${s.recent.of}`) : h("span", {}, "no results yet"),
          s.best > s.current ? h("span", {}, `best ${s.best}`) : null)),
      h("div", { class: "dots", role: "img", "aria-label": s.outcomes.slice(-10).map((o) => DOT[o][1]).join(", ") || "no results yet" },
        s.outcomes.slice(-10).map((o) => h("span", { class: `dot ${o}`, title: DOT[o][1] }, DOT[o][0]))),
      h("span", { class: "reward", title: "Current streak" }, s.current ? `🔥${s.current}` : "0"))));
  }
}

async function reload() {
  await Promise.all([loadTasks(), refreshWallet(), refreshBadges()]);
}

// add form: repeat controls
const DAYS = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"];
$(".repeat-weekly .days").append(...DAYS.map((d) => h("label", {}, h("input", { type: "checkbox", name: "day", value: d }), d[0] + d[1].toLowerCase())));
$("#addForm [name=repeatKind]").addEventListener("change", (e) => {
  $(".repeat-every").hidden = e.target.value !== "every";
  $(".repeat-weekly").hidden = e.target.value !== "weekly";
});

function repeatFromForm(form) {
  const f = new FormData(form);
  const kind = f.get("repeatKind");
  if (!kind) return null;
  if (kind === "daily") return "daily";
  if (kind === "every") return `every:${f.get("everyN") || 2}`;
  if (kind === "weekly") {
    const days = f.getAll("day");
    if (!days.length) throw new Error("Pick at least one weekday.");
    return `weekly:${days.join(",")}`;
  }
  const due = f.get("due");
  if (!due) throw new Error("A monthly task needs a due date.");
  return `monthly:${new Date(due).getDate()}`;
}

$("#addForm").addEventListener("submit", run(async (e) => {
  const form = e.target;
  const f = new FormData(form);
  const repeat = repeatFromForm(form);
  if (repeat && !f.get("due")) throw new Error("A repeating task needs a due time to repeat from.");
  const body = { title: f.get("title"), points: Number(f.get("points")), notes: f.get("notes") || "",
    project: f.get("project") || "", tags: f.get("tags") || "", due: fromLocalInput(f.get("due")), repeat };
  if (f.get("penalty") !== "") body.penalty = Number(f.get("penalty"));
  await api("POST", "/api/tasks", body);
  form.reset();
  $(".repeat-every").hidden = $(".repeat-weekly").hidden = true;
  form.querySelector("details").open = false;
  form.querySelector("[name=title]").focus();
  await reload();
}));

// edit dialog
let editing = null;
function editTask(t) {
  editing = t;
  const f = $("#editForm").elements;
  f.title.value = t.title;
  f.points.value = t.points;
  f.penalty.value = t.penalty;
  f.due.value = toLocalInput(t.due);
  f.repeat.value = t.repeat || "";
  f.project.value = t.project;
  f.tags.value = t.tags.join(" ");
  f.notes.value = t.notes;
  $("#editDialog").showModal();
}
$("#editDialog").addEventListener("close", run(async () => {
  const action = $("#editDialog").returnValue;
  const f = $("#editForm").elements;
  if (!editing) return;
  const t = editing;
  editing = null;
  if (action === "delete") {
    if (!confirm(`Delete "${t.title}"?`)) return;
    const r = await api("DELETE", `/api/tasks/${t.id}`);
    if (!r.deleted) toast("Sent to your partner. The task stays until they approve.");
  } else if (action === "save") {
    const saved = await api("PATCH", `/api/tasks/${t.id}`, {
      title: f.title.value, points: Number(f.points.value),
      penalty: f.penalty.value === "" ? null : Number(f.penalty.value),
      due: fromLocalInput(f.due.value), repeat: f.repeat.value || null,
      project: f.project.value, tags: f.tags.value, notes: f.notes.value,
    });
    if (saved.change) toast(`Your partner has to approve: ${saved.change.summary}`);
  } else return;
  await reload();
}));

// --- offers ----------------------------------------------------------------------------------------

function offerItem(o) {
  const isOwner = state.me.role === "owner";
  const meta = h("div", { class: "meta" },
    h("span", {}, `from ${o.from}`),
    o.due ? h("span", {}, `due ${fmtWhen(o.due)}`) : null,
    o.penalty ? h("span", { class: "late" }, `−${fmtPts(o.penalty)} if missed`) : null,
    o.project ? h("span", {}, `@${o.project}`) : null,
    ...o.tags.map((x) => h("span", {}, `#${x}`)),
    o.status !== "pending" ? h("span", { class: "status" }, o.status) : null);
  const body = h("div", { class: "body" }, h("div", { class: "title" }, o.title), meta,
    o.notes ? h("div", { class: "notes" }, o.notes) : null,
    o.declineNote ? h("div", { class: "notes" }, `Declined: ${o.declineNote}`) : null);
  if (o.status === "pending") {
    const actions = h("div", { class: "actions" });
    if (isOwner) {
      const pts = h("input", { type: "number", min: "0.01", step: "any", value: o.points, class: "pts", "aria-label": "Points" });
      const note = h("input", { placeholder: "Note if declining" });
      actions.append(pts, h("button", { class: "primary", onclick: run(async () => {
        await api("POST", `/api/offers/${o.id}/accept`, Number(pts.value) !== o.points ? { points: Number(pts.value) } : {});
        toast("Accepted: it's on your list"); await loadOffers(); await refreshBadges();
      }) }, "Accept"), note, h("button", { class: "danger", onclick: run(async () => {
        await api("POST", `/api/offers/${o.id}/decline`, { note: note.value });
        toast("Declined"); await loadOffers(); await refreshBadges();
      }) }, "Decline"));
    } else {
      actions.append(h("button", { class: "ghost", onclick: run(async () => {
        await api("POST", `/api/offers/${o.id}/withdraw`); await loadOffers();
      }) }, "Withdraw"));
    }
    body.append(actions);
  }
  return h("li", { class: `task offer ${o.status}` }, h("span", {}), body, h("span", { class: "reward" }, fmtPts(o.points)));
}

async function loadOffers() {
  const partner = state.me.role === "partner";
  $("#offerForm").hidden = !partner;
  $("#offersHint").textContent = partner
    ? "Offer your partner a task, with a penalty if you like. It only joins their list when they accept."
    : "Tasks people offer you. Nothing joins your list until you accept it. Make invite links in Settings.";
  const os = await api("GET", "/api/offers");
  $("#offerList").replaceChildren(...(os.length ? os.map(offerItem) : [h("li", { class: "empty" }, "No offers yet.")]));
}

$("#offerForm").addEventListener("submit", run(async (e) => {
  const f = new FormData(e.target);
  const body = { title: f.get("title"), points: Number(f.get("points")), notes: f.get("notes") || "", due: fromLocalInput(f.get("due")) };
  if (f.get("penalty") !== "") body.penalty = Number(f.get("penalty"));
  await api("POST", "/api/offers", body);
  e.target.reset();
  toast("Offer sent");
  await loadOffers();
}));

// --- review ----------------------------------------------------------------------------------------

function changeItem(c) {
  const partner = state.me.role === "partner";
  const note = h("input", { placeholder: "Note (optional)" });
  const after = async (msg) => { toast(msg); await loadReview(); await refreshBadges(); };
  return h("li", { class: "task change" }, h("span", {}),
    h("div", { class: "body" }, h("div", { class: "title" }, c.title),
      h("div", { class: "notes" }, c.summary),
      h("div", { class: "actions" },
        ...(partner ? [note,
          h("button", { class: "primary", onclick: run(async () => { await api("POST", `/api/changes/${c.id}/approve`, { note: note.value }); await after("Approved"); }) }, "Approve"),
          h("button", { class: "danger", onclick: run(async () => { await api("POST", `/api/changes/${c.id}/deny`, { note: note.value }); await after("Denied"); }) }, "Deny")]
          : [h("span", { class: "muted" }, "Waiting for your partner. "),
            h("button", { class: "ghost", onclick: run(async () => { await api("POST", `/api/changes/${c.id}/cancel`); await after("Cancelled"); }) }, "Cancel request")]))));
}

async function loadReview() {
  loadStreaks().catch(() => {});
  const [ts, cs] = await Promise.all([api("GET", "/api/tasks?status=done"), api("GET", "/api/changes")]);
  $("#changeSection").hidden = !cs.length;
  $("#changeList").replaceChildren(...cs.map(changeItem));
  const partner = state.me.role === "partner";
  $("#reviewHint").textContent = !state.hasPartner
    ? "Add an accountability partner in Settings to have finished tasks reviewed."
    : partner ? "Approve what was really done. Rejecting takes the points back."
      : "These are waiting for your partner. You can still undo them.";
  $("#reviewList").replaceChildren(...(ts.length ? ts.map((t) => taskItem(t, { review: partner }))
    : [h("li", { class: "empty" }, "Nothing waiting for review.")]));
  if (location.hash.startsWith("#review-")) document.getElementById(`task-${location.hash.slice(8)}`)?.scrollIntoView();
}

async function refreshBadges() {
  const [rev, apps, offers, changes] = await Promise.all([
    api("GET", "/api/tasks?status=done"), api("GET", "/api/apps"), api("GET", "/api/offers?status=pending"),
    api("GET", "/api/changes")]);
  const oc = $("#offerCount");
  oc.hidden = state.me.role !== "owner" || !offers.length;
  oc.textContent = offers.length;
  const rc = $("#reviewCount");
  const waiting = rev.length + changes.length;
  rc.hidden = !waiting;
  rc.textContent = waiting;
  const pc = $("#pairCount");
  pc.hidden = !apps.pending.length;
  pc.textContent = apps.pending.length;
}

// --- history ---------------------------------------------------------------------------------------

const KIND = { earn: "Earned", revoke: "Taken back", penalty: "Penalty", spend: "Spent", adjust: "Adjustment" };
async function loadHistory(fresh) {
  if (fresh) { state.historyBefore = null; $("#historyList").replaceChildren(); }
  const q = new URLSearchParams({ limit: 50, ...(state.historyBefore ? { before: state.historyBefore } : {}) });
  const es = await api("GET", `/api/ledger?${q}`);
  if (fresh && !es.length) $("#historyList").append(h("li", { class: "empty" }, "No points yet. Finish a task!"));
  for (const e of es) {
    const what = e.app ? `${e.app.name}${e.item ? ": " + e.item : ""}` : e.task?.title || e.item || e.note;
    $("#historyList").append(h("li", {},
      h("div", {}, h("div", {}, what || KIND[e.kind]), h("div", { class: "when" },
        `${KIND[e.kind]} · ${fmtWhen(e.at)}${e.device ? " · " + e.device : ""}${e.note && what !== e.note ? " · " + e.note : ""}`)),
      h("div", { class: `amt ${e.points >= 0 ? "plus" : "minus"}` }, (e.points >= 0 ? "+" : "−") + fmtPts(Math.abs(e.points)))));
  }
  state.historyBefore = es.length ? es[es.length - 1].id : state.historyBefore;
  $("#moreHistory").hidden = es.length < 50;
}
$("#moreHistory").addEventListener("click", run(() => loadHistory(false)));

// --- apps ------------------------------------------------------------------------------------------

async function loadApps() {
  const r = await api("GET", "/api/apps");
  const owner = state.me.role === "owner";
  $("#pairForm").hidden = !owner;
  $("#pendingPairs").replaceChildren(...r.pending.map((p) => h("li", {},
    h("span", {}, `${p.name} is waiting with code `), h("b", {}, p.code),
    owner ? h("button", { class: "primary", onclick: run(async () => {
      await api("POST", "/api/apps/approve", { code: p.code }); toast(`Paired ${p.name}`); await loadApps(); await refreshBadges();
    }) }, "Approve") : null,
    owner ? h("button", { class: "ghost", onclick: run(async () => {
      await api("POST", "/api/apps/approve", { code: p.code, approve: false }); await loadApps(); await refreshBadges();
    }) }, "Decline") : null)));
  $("#appList").replaceChildren(...(r.apps.length ? r.apps.map((a) => h("li", {},
    h("div", { class: "body" }, h("b", {}, a.name),
      h("div", { class: "muted" }, `${fmtPts(a.spent)} pts spent · ` + (a.revoked ? "revoked" : a.lastSeen ? `last seen ${fmtWhen(a.lastSeen)}` : "never used"))),
    owner && !a.revoked ? h("button", { class: "danger", onclick: run(async () => {
      if (!confirm(`Stop ${a.name} from spending your points?`)) return;
      await api("DELETE", `/api/apps/${a.id}`); await loadApps();
    }) }, "Revoke") : null))
    : [h("li", { class: "empty" }, "No apps yet. Add Bounty to an app with the bounty-integrate skill, then pair it here.")]));
}
$("#pairForm").addEventListener("submit", run(async (e) => {
  const r = await api("POST", "/api/apps/approve", { code: new FormData(e.target).get("code") });
  e.target.reset();
  toast(`Paired ${r.name}`);
  await loadApps();
  await refreshBadges();
}));

// --- settings --------------------------------------------------------------------------------------

async function loadSettings() {
  const owner = state.me.role === "owner";
  $("#whoami").textContent = `${state.me.name}, ${owner ? "owner: you earn and spend the points" : "accountability partner: you review tasks"}.`;
  const users = await api("GET", "/api/users");
  const partner = users.find((u) => u.role === "partner");
  $("#partnerInfo").replaceChildren(partner
    ? h("p", {}, `${partner.name} reviews your finished tasks.`,
      owner ? h("button", { class: "danger", onclick: run(async () => {
        if (!confirm(`Remove ${partner.name} as your partner?`)) return;
        await api("DELETE", `/api/users/${partner.id}`); await start();
      }) }, "Remove") : null)
    : h("p", { class: "muted" }, "Nobody yet. A partner approves or rejects what you check off; rejected tasks lose their points."));
  $("#partnerForm").hidden = !owner || Boolean(partner);
  $("#adjustCard").hidden = !(state.me.role === "partner" || !state.hasPartner);
  $("#settingsForm").hidden = !owner;
  $("#inviteCard").hidden = !owner;
  if (owner) await loadInvites();
  if (owner) {
    const s = await api("GET", "/api/settings");
    for (const [k, v] of Object.entries(s)) {
      const input = $("#settingsForm").elements[k];
      if (input) input.value = v ?? "";
    }
  }
  updatePushState();
}

async function loadInvites() {
  const ivs = (await api("GET", "/api/invites")).filter((i) => !i.revoked);
  $("#inviteList").replaceChildren(...ivs.map((i) => h("li", {}, h("span", {}, i.label),
    h("button", { class: "danger", onclick: run(async () => {
      if (!confirm(`Turn off the link for ${i.label}?`)) return;
      await api("DELETE", `/api/invites/${i.id}`); await loadInvites();
    }) }, "Revoke"))));
}

$("#inviteForm").addEventListener("submit", run(async (e) => {
  const i = await api("POST", "/api/invites", { label: new FormData(e.target).get("label") });
  e.target.reset();
  const url = location.origin + i.path;
  // The link holds the secret and is only shown now, so offer it straight to the clipboard.
  try { await navigator.clipboard.writeText(url); toast("Link copied. Send it to them."); }
  catch { prompt("Send this link:", url); }
  await loadInvites();
}));

$("#partnerForm").addEventListener("submit", run(async (e) => {
  const f = new FormData(e.target);
  await api("POST", "/api/users", { name: f.get("name"), password: f.get("password") });
  e.target.reset();
  toast("Partner added. They can log in here with that name and password.");
  await start();
}));

$("#adjustForm").addEventListener("submit", run(async (e) => {
  const f = new FormData(e.target);
  await api("POST", "/api/ledger/adjust", { points: Number(f.get("points")), note: f.get("note") });
  e.target.reset();
  toast("Applied");
  await refreshWallet();
}));

$("#settingsForm").addEventListener("submit", run(async (e) => {
  const body = {};
  for (const [k, v] of new FormData(e.target)) body[k] = k === "reminderMinutes" ? (v === "" ? null : Number(v)) : v;
  await api("PATCH", "/api/settings", body);
  toast("Saved");
}));

$("#testNotify").addEventListener("click", run(async () => {
  await api("POST", "/api/notifications/test");
  toast("Sent. Check ntfy, this browser's notifications, or the Android app.");
}));

// --- push ------------------------------------------------------------------------------------------

const b64ToBytes = (s) => {
  const pad = "=".repeat((4 - (s.length % 4)) % 4);
  const raw = atob((s + pad).replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from(raw, (c) => c.charCodeAt(0));
};

async function updatePushState() {
  const el = $("#pushState");
  const btn = $("#pushBtn");
  if (!("serviceWorker" in navigator) || !("PushManager" in window)) {
    btn.hidden = true;
    if (window.BountyAndroid) {
      el.replaceChildren("The Android app checks for notifications every 15 minutes. ",
        h("button", { class: "ghost", onclick: () => window.BountyAndroid.changeServer() }, "Change server"));
      return;
    }
    el.textContent =
      "This browser can't receive push here. Web push needs HTTPS (Tailscale can provide it: tailscale serve) or localhost. ntfy works anywhere.";
    return;
  }
  const reg = await navigator.serviceWorker.ready;
  const sub = await reg.pushManager.getSubscription();
  btn.textContent = sub ? "Turn off notifications on this device" : "Enable notifications on this device";
  el.textContent = sub ? "This device gets notifications." : "";
}

$("#pushBtn").addEventListener("click", run(async () => {
  const reg = await navigator.serviceWorker.ready;
  const existing = await reg.pushManager.getSubscription();
  if (existing) {
    await api("POST", "/api/push/unsubscribe", { endpoint: existing.endpoint });
    await existing.unsubscribe();
  } else {
    if ((await Notification.requestPermission()) !== "granted") throw new Error("Notifications are blocked for this site.");
    const { key } = await api("GET", "/api/push/key");
    const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: b64ToBytes(key) });
    await api("POST", "/api/push/subscribe", sub.toJSON());
  }
  await updatePushState();
}));

// --- start -----------------------------------------------------------------------------------------

async function start() {
  try {
    const me = await api("GET", "/api/me");
    state.me = me.user;
    state.hasPartner = me.hasPartner;
  } catch {
    return;
  }
  $("#auth").hidden = true;
  $("#main").hidden = false;
  document.body.dataset.role = state.me.role;
  $("#addForm").hidden = false;
  await Promise.all([refreshWallet(), refreshBadges()]);
  // Repeats are worked out in the owner's timezone; save this device's the first time.
  if (state.me.role === "owner" && !(await api("GET", "/api/settings")).timezone) {
    api("PATCH", "/api/settings", { timezone: Intl.DateTimeFormat().resolvedOptions().timeZone }).catch(() => {});
  }
  const view = location.hash.slice(1).split("-")[0];
  showView(["tasks", "offers", "review", "history", "apps", "settings"].includes(view) ? view
    : state.me.role === "partner" ? "review" : "tasks");
}

if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible" && state.me) reload().catch(() => {});
});
window.addEventListener("hashchange", () => {
  const view = location.hash.slice(1).split("-")[0];
  if (state.me && view) showView(view);
});
start();
