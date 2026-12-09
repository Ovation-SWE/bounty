import { uuid } from "/capture-queue.js";

// The page behind an invite link: no login, just send an offer. Text goes through textContent.
const token = location.hash.slice(1);
const form = document.getElementById("offerForm");
const msg = document.getElementById("msg");

const info = token ? await fetch(`/api/inbox/${encodeURIComponent(token)}`).then((r) => (r.ok ? r.json() : null)).catch(() => null) : null;
if (!info) {
  document.getElementById("gone").hidden = false;
} else {
  document.getElementById("heading").textContent = `Offer ${info.owner} a task`;
  document.getElementById("hint").textContent = `${info.owner} decides whether to accept it, and may change the points.`;
  form.elements.name.value = localStorage.getItem("bountyGuestName") || "";
  form.hidden = false;
  let key = uuid(); // one per form fill, so a retried tap sends the offer once
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = new FormData(form);
    localStorage.setItem("bountyGuestName", f.get("name"));
    const due = f.get("due");
    const body = { name: f.get("name"), title: f.get("title"), points: Number(f.get("points")),
      notes: f.get("notes") || "", due: due ? new Date(due).toISOString() : null, idem_key: key };
    msg.className = "";
    try {
      const r = await fetch(`/api/inbox/${encodeURIComponent(token)}`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      const data = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Couldn't send that. Check the fields.");
      for (const n of ["title", "points", "due", "notes"]) form.elements[n].value = "";
      key = uuid();
      msg.textContent = `Sent. ${info.owner} will see it.`;
    } catch (err) {
      msg.className = "err";
      msg.textContent = err.message;
    }
  });
}
