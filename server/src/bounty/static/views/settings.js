// Settings as sub-pages: a list on a phone (tap in, back out), list and page side by side on a wide screen.

import { del, get, patch, post } from "../lib/api.js";
import { go, link } from "../lib/router.js";
import { prefs, setPref } from "../lib/prefs.js";
import { isOwner, state } from "../lib/store.js";
import { add, ask, fill, h, icon, run, showOnce, toast } from "../lib/ui.js";
import { calendar, data } from "./settingsData.js";

const PAGES = [
  ["account", "Account", "user"],
  ["members", "Partner and invites", "user"],
  ["notifications", "Notifications", "bell"],
  ["appearance", "Appearance", "sidebar"],
  ["apps", "Apps", "apps"],
  ["calendar", "Calendar", "upcoming"],
  ["data", "Data", "folder"],
];

let hooks = { logout: async () => {}, restart: async () => {} };
export const setSettingsHooks = (h_) => { hooks = h_; };

export default {
  title: (arg) => PAGES.find(([k]) => k === arg)?.[1] || "Settings",
  back: (arg) => (arg ? "#settings" : null),
  async render(main, arg) {
    if (arg === "apps") { go("points", "apps", { replace: true }); return; }
    const page = PAGES.find(([k]) => k === arg) ? arg : null;
    const nav = h("nav", { class: "settings-nav", "aria-label": "Settings" }, PAGES.map(([k, l, ic]) =>
      h("a", { href: k === "apps" ? "#points/apps" : link("settings", k), class: `link-row${page === k ? " on" : ""}`,
        "aria-current": page === k ? "page" : null }, icon(ic), h("span", { class: "grow" }, l), icon("chevron", "ico sm muted"))));
    const body = h("div", { class: "settings-page" });
    fill(main, h("div", { class: `settings${page ? " has-page" : ""}` }, nav, body));
    const wide = matchMedia("(min-width: 1024px)").matches;
    const show = page || (wide ? "account" : null);
    if (show) {
      if (!page) nav.querySelector(`a[href="${link("settings", show)}"]`)?.classList.add("on");
      await ({ account, members, notifications, appearance, calendar, data })[show](body);
    }
  },
};

// --- account ------------------------------------------------------------------------------------------

async function account(el) {
  const owner = isOwner();
  fill(el, h("div", { class: "card" },
    h("h3", {}, state.me.name),
    h("p", { class: "muted" }, owner ? "Owner: you earn and spend the points." : "Accountability partner: you review tasks and can offer new ones."),
    h("button", { type: "button", class: "ghost", onclick: run(hooks.logout) }, "Log out")));
  if (owner) add(el, await serverSettings(["timezone", "publicUrl"], "Server"));
}

const LABELS = {
  ntfyServer: ["ntfy server", "https://ntfy.sh"], ntfyOwnerTopic: ["Your ntfy topic", "a long random name"],
  ntfyPartnerTopic: ["Partner's ntfy topic", ""], ntfyToken: ["ntfy access token", ""],
  reminderMinutes: ["Remind me before due (minutes)", "60"], timezone: ["Timezone", "America/Denver"],
  publicUrl: ["Bounty's address for links", "http://nas.tailnet.ts.net:8777"],
};

async function serverSettings(keys, title) {
  const s = await get("/api/settings");
  const f = h("form", { class: "card fields" }, h("h3", { class: "wide" }, title),
    ...keys.map((k) => h("label", { class: "field" }, h("span", {}, LABELS[k][0]),
      h("input", { name: k, value: s[k] ?? "", placeholder: LABELS[k][1], autocomplete: "off",
        ...(k === "ntfyToken" ? { type: "password" } : k === "reminderMinutes" ? { type: "number", min: "0", max: "10080" } : {}) }))),
    h("div", { class: "row wide" }, h("button", { class: "primary" }, "Save")));
  f.addEventListener("submit", run(async () => {
    const body = {};
    for (const [k, v] of new FormData(f)) body[k] = k === "reminderMinutes" ? (v === "" ? null : Number(v)) : v;
    await patch("/api/settings", body);
    toast("Saved");
  }));
  return f;
}

// --- partner and invites ------------------------------------------------------------------------------

async function members(el) {
  const owner = isOwner();
  const users = await get("/api/users");
  const partner = users.find((u) => u.role === "partner");
  const card = h("div", { class: "card" }, h("h3", {}, "Accountability partner"));
  if (partner) {
    add(card, h("p", {}, `${partner.name} reviews your finished tasks.`),
      owner ? h("button", { type: "button", class: "danger", onclick: run(async () => {
        if (!(await ask({ title: `Remove ${partner.name} as your partner?`, ok: "Remove", danger: true }))) return;
        await del(`/api/users/${partner.id}`); await hooks.restart();
      }) }, "Remove partner") : null);
  } else {
    add(card, h("p", { class: "muted" }, "Nobody yet. A partner approves or rejects what you check off; rejected tasks lose their points."));
    if (owner) {
      const f = h("form", { class: "fields" },
        h("label", { class: "field" }, h("span", {}, "Name"), h("input", { name: "name", required: true })),
        h("label", { class: "field" }, h("span", {}, "Password"), h("input", { name: "password", type: "password", minlength: "8", required: true, autocomplete: "new-password" })),
        h("div", { class: "row wide" }, h("button", { class: "primary" }, "Add partner")));
      f.addEventListener("submit", run(async () => {
        const d = new FormData(f);
        await post("/api/users", { name: d.get("name"), password: d.get("password") });
        toast("Partner added. They can log in here with that name and password.");
        await hooks.restart();
      }));
      add(card, f);
    }
  }
  fill(el, card);
  if (owner) add(el, await invites());
}

async function invites() {
  const card = h("div", { class: "card" }, h("h3", {}, "Invite links"),
    h("p", { class: "muted" }, "Anyone with a link can offer you tasks, no account needed. Nothing reaches your list until you accept it, and only your partner can attach a penalty."));
  const list = h("ul", { class: "plain" });
  const draw = async () => {
    const ivs = (await get("/api/invites")).filter((i) => !i.revoked);
    fill(list, ...ivs.map((i) => h("li", {}, h("span", { class: "grow" }, i.label),
      h("button", { type: "button", class: "danger", onclick: run(async () => {
        if (!(await ask({ title: `Turn off the link for ${i.label}?`, ok: "Turn off", danger: true }))) return;
        await del(`/api/invites/${i.id}`); await draw();
      }) }, "Revoke"))));
  };
  const label = h("input", { name: "label", placeholder: "Who it's for, e.g. Sam", required: true, "aria-label": "Who it's for" });
  const f = h("form", { class: "row" }, label, h("button", { class: "primary" }, "Make link"));
  f.addEventListener("submit", run(async () => {
    const i = await post("/api/invites", { label: label.value });
    f.reset();
    showOnce({ title: "Send this link", body: "It's shown only now. Anyone with it can offer you tasks.", text: location.origin + i.path });
    await draw();
  }));
  add(card, f, list);
  await draw();
  return card;
}

// --- notifications ------------------------------------------------------------------------------------

const b64ToBytes = (s) => {
  const pad = "=".repeat((4 - (s.length % 4)) % 4);
  const raw = atob((s + pad).replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from(raw, (c) => c.charCodeAt(0));
};

async function notifications(el) {
  const status = h("p", { class: "muted" });
  const btn = h("button", { type: "button", class: "ghost" }, "Enable notifications on this device");
  const card = h("div", { class: "card" }, h("h3", {}, "This device"), h("div", { class: "row wrap" }, btn,
    h("button", { type: "button", class: "ghost", onclick: run(async () => {
      await post("/api/notifications/test");
      toast("Sent. Check ntfy, this browser's notifications, or the Android app.");
    }) }, "Send a test")), status);
  const update = async () => {
    if (!("serviceWorker" in navigator) || !("PushManager" in window)) {
      btn.hidden = true;
      if (window.BountyAndroid) {
        fill(status, "The Android app checks for notifications every 15 minutes. ",
          h("button", { type: "button", class: "ghost", onclick: () => window.BountyAndroid.changeServer() }, "Change server"));
      } else {
        status.textContent = "This browser can't receive push here. Web push needs HTTPS (Tailscale can provide it: tailscale serve) or localhost. ntfy works anywhere.";
      }
      return;
    }
    const reg = await navigator.serviceWorker.ready;
    const sub = await reg.pushManager.getSubscription();
    btn.textContent = sub ? "Turn off notifications on this device" : "Enable notifications on this device";
    status.textContent = sub ? "This device gets notifications." : "";
  };
  btn.addEventListener("click", run(async () => {
    const reg = await navigator.serviceWorker.ready;
    const existing = await reg.pushManager.getSubscription();
    if (existing) {
      await post("/api/push/unsubscribe", { endpoint: existing.endpoint });
      await existing.unsubscribe();
    } else {
      if ((await Notification.requestPermission()) !== "granted") throw new Error("Notifications are blocked for this site.");
      const { key } = await get("/api/push/key");
      const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: b64ToBytes(key) });
      await post("/api/push/subscribe", sub.toJSON());
    }
    await update();
  }));
  fill(el, card);
  update().catch(() => {});
  if (isOwner()) add(el, await serverSettings(["reminderMinutes", "ntfyServer", "ntfyOwnerTopic", "ntfyPartnerTopic", "ntfyToken"], "Reminders and ntfy"));
}

// --- appearance ---------------------------------------------------------------------------------------

function appearance(el) {
  const p = prefs();
  const radios = (name, opts) => h("div", { class: "seg", role: "radiogroup", "aria-label": name },
    ...opts.map(([v, l]) => h("button", { type: "button", role: "radio", "aria-checked": String(p[name] === v), class: p[name] === v ? "on" : "",
      onclick: () => { setPref(name, v); appearance(el); } }, l)));
  fill(el, h("div", { class: "card" },
    h("h3", {}, "Theme"), radios("theme", [["auto", "Auto"], ["light", "Light"], ["dark", "Dark"]]),
    h("h3", { class: "mt" }, "Density"), radios("density", [["comfortable", "Comfortable"], ["compact", "Compact"]]),
    h("p", { class: "muted small mt" }, "Saved on this device only.")));
}
