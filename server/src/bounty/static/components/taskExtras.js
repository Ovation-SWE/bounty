// Under an open task in the detail pane: its files, its comments (your own notes)
// and a collapsible activity timeline. Loads its own data; the server decides who may see it.

import { del, get, patch, post } from "../lib/api.js";
import { state } from "../lib/store.js";
import { add, ask, fill, fmtWhen, h, icon, run, toast } from "../lib/ui.js";

const IMAGE = new Set(["image/png", "image/jpeg", "image/gif", "image/webp"]);
let limit = null; // bytes; from /api/attachments/limits, once
let activityOpen = false; // kept while the pane redraws

export const fmtSize = (n) => (n >= 1048576 ? `${(n / 1048576).toFixed(1)} MB` : n >= 1024 ? `${Math.round(n / 1024)} KB` : `${n} B`);

/** Upload one file as the request body, reporting progress (0..1). Resolves to the attachment. */
export function upload(taskId, file, onProgress, commentId = null) {
  const q = new URLSearchParams({ name: file.name || "file", ...(commentId ? { comment: commentId } : {}) });
  return new Promise((resolve, reject) => {
    const x = new XMLHttpRequest();
    x.open("POST", `/api/tasks/${taskId}/attachments?${q}`);
    x.setRequestHeader("Content-Type", file.type || "application/octet-stream");
    x.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total);
    x.onload = () => {
      let data = null;
      try { data = JSON.parse(x.responseText); } catch { /* empty */ }
      if (x.status >= 200 && x.status < 300) resolve(data);
      else reject(new Error(data?.detail || `Upload failed (${x.status}).`));
    };
    x.onerror = () => reject(new TypeError("Can't reach Bounty right now."));
    x.send(file);
  });
}

const KIND = {
  created: "added it", updated: (d) => `changed ${(d.fields || []).join(", ")}`, completed: "checked it off",
  reopened: "undid the check-off", approved: "approved it", rejected: "rejected it",
  deleted: (d) => (d.archived ? "archived it" : "deleted it"), commented: "commented",
  attached: (d) => `attached ${d.name || "a file"}`, change_requested: (d) => `asked to change: ${d.summary || ""}`,
  postponed: "moved it later", postpone_undone: "moved it back (doesn't count as postponed)",
};
export const activityText = (e) => {
  const k = KIND[e.kind];
  return typeof k === "function" ? k(e.data) : k || e.kind;
};

export function taskExtras(t) {
  const files = h("div", { class: "extras-files" });
  const thread = h("div", { class: "extras-thread" });
  const timeline = h("ol", { class: "timeline" });
  const log = h("details", { class: "extras-activity", open: activityOpen }, h("summary", {}, "Activity"), timeline);
  log.addEventListener("toggle", () => { activityOpen = log.open; if (log.open) loadActivity().catch(() => {}); });
  const progress = h("progress", { max: 1, value: 0, hidden: true });

  const picker = h("input", { type: "file", multiple: true, hidden: true, "aria-label": "Attach files" });
  picker.addEventListener("change", run(async () => {
    const chosen = [...picker.files];
    picker.value = "";
    await sendFiles(chosen);
  }));

  async function sendFiles(list, commentId = null) {
    if (limit == null) limit = (await get("/api/attachments/limits")).maxBytes;
    for (const f of list) {
      if (f.size > limit) { toast(`${f.name} is too big (the limit is ${fmtSize(limit)}).`); continue; }
      progress.hidden = false;
      progress.value = 0;
      try { await upload(t.id, f, (p) => { progress.value = p; }, commentId); } finally { progress.hidden = true; }
    }
    await load();
  }

  const box = h("textarea", { rows: 2, placeholder: "Add a comment", "aria-label": "Comment", maxlength: 10000 });
  const send = run(async () => {
    const body = box.value.trim();
    if (!body) return;
    await post(`/api/tasks/${t.id}/comments`, { body });
    box.value = "";
    await load();
  });
  box.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) send(e); });

  const wrap = h("section", { class: "task-extras" },
    h("div", { class: "extras-head" }, h("h3", {}, "Files"), h("span", { class: "spacer" }),
      h("button", { type: "button", class: "ghost small", onclick: () => picker.click() }, "Attach file"), picker),
    progress, files,
    h("h3", {}, "Comments"), thread,
    h("div", { class: "comment-box" }, box,
      h("div", { class: "row end" }, h("button", { type: "button", class: "primary", onclick: send }, "Comment"))),
    log);

  // Files dropped on the pane attach to the task.
  wrap.addEventListener("dragover", (e) => { if (e.dataTransfer?.types.includes("Files")) e.preventDefault(); });
  wrap.addEventListener("drop", (e) => {
    if (!e.dataTransfer?.files.length) return;
    e.preventDefault();
    run(() => sendFiles([...e.dataTransfer.files]))();
  });

  function fileRow(a) {
    const mine = a.authorId === state.me.id;
    return h("li", { class: "file" },
      IMAGE.has(a.mime) ? h("img", { src: a.url, alt: "", loading: "lazy", class: "thumb" }) : null,
      h("a", { href: a.url, download: a.name, class: "grow" }, a.name),
      h("span", { class: "muted small" }, fmtSize(a.size)),
      mine ? h("button", { type: "button", class: "icon-btn", "aria-label": `Remove ${a.name}`, onclick: run(async () => {
        if (!(await ask({ title: `Remove “${a.name}”?`, ok: "Remove", danger: true }))) return;
        await del(`/api/attachments/${a.id}`);
        await load();
      }) }, icon("trash")) : null);
  }

  function commentRow(c) {
    const mine = c.authorId === state.me.id;
    const body = h("p", { class: "comment-body" }, c.body);
    const li = h("li", { class: "comment" },
      h("div", { class: "row small" }, h("strong", {}, c.author || "someone"),
        h("span", { class: "muted" }, fmtWhen(c.created) + (c.edited ? " (edited)" : "")), h("span", { class: "spacer" }),
        mine ? h("button", { type: "button", class: "ghost small", onclick: () => editing() }, "Edit") : null,
        mine ? h("button", { type: "button", class: "ghost small", onclick: run(async () => {
          if (!(await ask({ title: "Delete this comment?", body: c.attachments.length ? "Its files go with it." : "", ok: "Delete", danger: true }))) return;
          await del(`/api/comments/${c.id}`);
          await load();
        }) }, "Delete") : null),
      body,
      c.attachments.length ? h("ul", { class: "files" }, c.attachments.map(fileRow)) : null);
    function editing() {
      const ta = h("textarea", { rows: 3, "aria-label": "Edit comment", maxlength: 10000 });
      ta.value = c.body;
      const form = h("div", { class: "comment-box" }, ta, h("div", { class: "row end" },
        h("button", { type: "button", class: "ghost", onclick: () => form.replaceWith(body) }, "Cancel"),
        h("button", { type: "button", class: "primary", onclick: run(async () => {
          if (!ta.value.trim()) return;
          await patch(`/api/comments/${c.id}`, { body: ta.value });
          await load();
        }) }, "Save")));
      body.replaceWith(form);
      ta.focus();
    }
    return li;
  }

  async function load() {
    const [cs, as] = await Promise.all([get(`/api/tasks/${t.id}/comments`), get(`/api/tasks/${t.id}/attachments`)]);
    const loose = as.filter((a) => !a.commentId);
    fill(files, loose.length ? h("ul", { class: "files" }, loose.map(fileRow)) : h("p", { class: "muted small" }, "No files."));
    fill(thread, cs.length ? h("ol", { class: "comments" }, cs.map(commentRow)) : h("p", { class: "muted small" }, "No comments yet."));
    if (log.open) await loadActivity();
  }

  async function loadActivity() {
    const es = await get(`/api/tasks/${t.id}/activity`, { limit: 100 });
    fill(timeline, es.length ? es.map((e) => h("li", {},
      h("span", { class: "muted small" }, fmtWhen(e.at)), " ",
      h("strong", {}, e.actor || "Bounty"), " ", activityText(e))) : h("li", { class: "muted small" }, "Nothing yet."));
  }

  load().catch((e) => add(thread, h("p", { class: "muted small" }, e.message)));
  return wrap;
}
