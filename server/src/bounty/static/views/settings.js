// Settings as sub-pages: a list on a phone (tap in, back out), list and page side by side on a wide screen.

import { api, del, get, patch, post } from "../lib/api.js";
import { go, link } from "../lib/router.js";
import { isAdmin, state } from "../lib/store.js";
import { add, ask, fill, h, icon, run, showOnce, toast } from "../lib/ui.js";
import { calendar, data } from "./settingsData.js";
import { aiPage } from "./ai.js";
import { goalsPage } from "./insights.js";
import { recoveryPage } from "./allowance.js";
import { appearancePage } from "./themes.js";

const PAGES = [
  ["account", "Account", "user"],
  ["members", "People", "people"],
  ["notifications", "Notifications", "bell"],
  ["goals", "Goals and days off", "flame"],
  ["recovery", "Pressure and recovery", "clock"],
  ["appearance", "Appearance", "sidebar"],
  ["apps", "Apps", "apps"],
  ["calendar", "Calendar", "upcoming"],
  ["data", "Data", "folder"],
  ["ai", "AI", "spark"],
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
      await ({ account, members, notifications, appearance: appearancePage, calendar, data, ai: aiPage, goals: goalsPage, recovery: recoveryPage })[show](body);
    }
  },
};

// --- account ------------------------------------------------------------------------------------------

async function account(el) {
  const a = state.account;
  fill(el, h("div", { class: "card" },
    h("h3", {}, state.me.name),
    h("p", { class: "muted" }, (isAdmin() ? "Admin: you add and remove members. " : "") + "You earn and spend your own points."
      + (a.partner ? ` ${a.partner.name} is your accountability partner.` : "")
      + (a.partnerOf.length ? ` You're the accountability partner of ${a.partnerOf.map((m) => m.name).join(", ")}.` : "")),
    h("button", { type: "button", class: "ghost", onclick: run(hooks.logout) }, "Log out")));
  add(el, await serverSettings(["timezone"], "You"));
  if (isAdmin()) add(el, await serverSettings(["publicUrl"], "Server"));
}

const LABELS = {
  ntfyServer: ["ntfy server", "https://ntfy.sh"], ntfyTopic: ["Your ntfy topic", "a long random name"],
  ntfyToken: ["ntfy access token", ""],
  reminderMinutes: ["Default reminder: minutes before due (tasks without reminders of their own)", "60"], timezone: ["Timezone", "America/Denver"],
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

// --- your partner, your contacts, members, invites ------------------------------------------------------

async function members(el) {
  const all = await get("/api/members");
  const a = state.account;
  const others = all.filter((m) => m.id !== state.me.id);

  // your accountability partner: one other member, with no powers; they hear about what you miss
  const pick = h("select", { name: "partner", "aria-label": "Your accountability partner" },
    h("option", { value: "" }, "Nobody"), ...others.map((m) => h("option", { value: String(m.id) }, m.name)));
  pick.value = a.partner ? String(a.partner.id) : "";
  const save = h("button", { type: "button", class: "primary", onclick: run(async () => {
    if (pick.value) await api("PUT", "/api/partner", { partner: Number(pick.value) });
    else await del("/api/partner");
    toast(pick.value ? "Saved" : "You have no accountability partner now");
    await hooks.restart();
  }) }, "Save");
  fill(el, h("div", { class: "card" }, h("h3", {}, "Your accountability partner"),
    h("p", { class: "muted" }, a.partner
      ? `${a.partner.name} hears when you miss a task, unless it's labelled #private. Misses on tasks they gave you come first. They can always offer you tasks, and that's all: they can't change your tasks or your points.`
      : "Nobody yet. A partner hears when you miss a task (not ones labelled #private), and can always offer you tasks. Nothing more."),
    others.length ? h("div", { class: "row" }, pick, save)
      : h("p", { class: "muted small" }, isAdmin() ? "Add a member below first." : "There's nobody else here yet.")));
  if (a.partnerOf.length) {
    add(el, h("div", { class: "card" }, h("h3", {}, "You're the partner of"),
      h("ul", { class: "plain" }, a.partnerOf.map((m) => h("li", {}, m.name))),
      h("p", { class: "muted small" }, h("a", { href: "#partner" }, "See what they've missed"), ".")));
  }

  // your contacts: the members who may offer you tasks (one-way: adding them doesn't let you offer to them)
  const contacts = others.filter((m) => m.isContact);
  const rest = others.filter((m) => !m.isContact && m.id !== a.partner?.id);
  const addPick = h("select", { "aria-label": "Member to add" }, rest.map((m) => h("option", { value: String(m.id) }, m.name)));
  add(el, h("div", { class: "card" }, h("h3", {}, "Who can offer you tasks"),
    h("p", { class: "muted" }, "The members you add here can send you offers. Your partner always can. Nothing reaches your list until you accept."),
    contacts.length ? h("ul", { class: "plain" }, contacts.map((m) => h("li", {}, h("span", { class: "grow" }, m.name),
      h("button", { type: "button", class: "ghost", onclick: run(async () => {
        await del(`/api/contacts/${m.id}`); toast(`${m.name} can't offer you tasks now`); await hooks.restart();
      }) }, "Remove")))) : h("p", { class: "muted small" }, "Nobody yet."),
    rest.length ? h("div", { class: "row" }, addPick, h("button", { type: "button", class: "primary", onclick: run(async () => {
      await post("/api/contacts", { member: Number(addPick.value) }); toast("Added"); await hooks.restart();
    }) }, "Add")) : null));

  if (isAdmin()) {
    const list = h("ul", { class: "plain" }, all.map((m) => h("li", {},
      h("span", { class: "grow" }, m.name, h("span", { class: "muted small" },
        m.isAdmin ? " · admin" : "")),
      m.isAdmin ? null : h("button", { type: "button", class: "danger", onclick: run(async () => {
        if (!(await ask({ title: `Remove ${m.name}?`, body: "Only a member with no tasks, points or apps of their own can be removed.", ok: "Remove", danger: true }))) return;
        await del(`/api/members/${m.id}`); toast(`Removed ${m.name}`); await hooks.restart();
      }) }, "Remove"))));
    const f = h("form", { class: "fields" },
      h("label", { class: "field" }, h("span", {}, "Name"), h("input", { name: "name", required: true, autocomplete: "off" })),
      h("label", { class: "field" }, h("span", {}, "Password"), h("input", { name: "password", type: "password", minlength: "8", required: true, autocomplete: "new-password" })),
      h("div", { class: "row wide" }, h("button", { class: "primary" }, "Add member")));
    f.addEventListener("submit", run(async () => {
      const d = new FormData(f);
      await post("/api/members", { name: d.get("name"), password: d.get("password") });
      toast("Added. They can log in here with that name and password.");
      await hooks.restart();
    }));
    add(el, h("div", { class: "card" }, h("h3", {}, "Members"),
      h("p", { class: "muted" }, "Everyone here has their own tasks, wallet and apps."), list, f));
  }
  add(el, await joining());
  add(el, await invites());
}

// --- who can sign up (the admin picks), and join links (anyone, unless sign-up is closed) ---------------

const SIGNUP = {
  open: ["Anyone", "Anyone who can reach this server can create an account from the login screen."],
  invite: ["With a join link", "Only people with a join link from a member can create an account."],
  closed: ["Nobody", "Nobody can sign up. The admin adds members above."],
};

async function joining() {
  const { signup } = await get("/api/settings");
  const card = h("div", { class: "card" }, h("h3", {}, "Joining"));
  if (isAdmin()) {
    const pick = h("select", { name: "signup", "aria-label": "Who can sign up" },
      ...Object.entries(SIGNUP).map(([v, [label]]) => h("option", { value: v }, label)));
    pick.value = signup;
    pick.addEventListener("change", run(async () => {
      await patch("/api/settings", { signup: pick.value });
      toast(`Sign-up: ${SIGNUP[pick.value][0].toLowerCase()}`);
      await hooks.restart();
    }));
    add(card, h("label", { class: "field" }, h("span", {}, "Who can sign up"), pick));
  }
  add(card, h("p", { class: "muted" }, SIGNUP[signup][1]
    + (signup === "open" ? " Send them this server's address, or a join link." : "")));
  if (signup === "closed") return card;

  const list = h("ul", { class: "plain" });
  const draw = async () => {
    const links = (await get("/api/join-links")).filter((j) => j.active);
    fill(list, ...links.map((j) => h("li", {},
      h("span", { class: "grow" }, j.label || "Join link",
        h("span", { class: "muted small" }, ` · until ${new Date(j.expires).toLocaleDateString()}`)),
      h("button", { type: "button", class: "danger", onclick: run(async () => {
        if (!(await ask({ title: "Turn off this join link?", ok: "Turn off", danger: true }))) return;
        await del(`/api/join-links/${j.id}`); await draw();
      }) }, "Revoke"))));
  };
  const label = h("input", { name: "label", placeholder: "Who it's for (optional)", "aria-label": "Who it's for" });
  const f = h("form", { class: "row" }, label, h("button", { class: "primary" }, "Make join link"));
  f.addEventListener("submit", run(async () => {
    const j = await post("/api/join-links", { label: label.value });
    f.reset();
    showOnce({ title: "Send this join link", body: "It's shown only now. It lets one person create an account, within 7 days.",
      text: location.origin + j.path });
    await draw();
  }));
  add(card, f, list);
  await draw();
  return card;
}

async function invites() {
  const card = h("div", { class: "card" }, h("h3", {}, "Invite links"),
    h("p", { class: "muted" }, "Anyone with a link can offer you tasks, no account needed. Nothing reaches your list until you accept it, and an offer through a link can't carry a penalty."));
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

// The native shell this page runs in, if any: the Android app (window.BountyAndroid) or the Mac app
// (window.BountyMac). Both offer changeServer(), checkNow() and appVersion().
const native = () => window.BountyAndroid || window.BountyMac || null;

// The native app's version, and its update check (older apps have neither: show nothing).
function appVersion() {
  const app = native();
  let v;
  try { v = JSON.parse(app?.appVersion?.() ?? "null"); } catch { v = null; }
  if (!v) return "";
  return h("span", { class: "row wrap" }, h("span", {}, `App version ${v.name}.`),
    v.updates && app.checkForUpdate
      ? h("button", { type: "button", class: "ghost", onclick: () => app.checkForUpdate() }, "Check for updates")
      : "");
}

async function notifications(el) {
  const status = h("p", { class: "muted" });
  const btn = h("button", { type: "button", class: "ghost" }, "Enable notifications on this device");
  const card = h("div", { class: "card" }, h("h3", {}, "This device"), h("div", { class: "row wrap" }, btn,
    h("button", { type: "button", class: "ghost", onclick: run(async () => {
      await post("/api/notifications/test");
      toast("Sent. Check ntfy, this browser's notifications, or the Android or Mac app.");
    }) }, "Send a test")), status);
  const update = async () => {
    // The Mac app's web view can't receive web push even over HTTPS; it polls instead.
    if (window.BountyMac || !("serviceWorker" in navigator) || !("PushManager" in window)) {
      btn.hidden = true;
      const app = native();
      if (app) {
        fill(status, window.BountyMac
          ? "The Mac app checks for notifications every minute, while it runs (it stays in the menu bar). "
          : "The Android app checks for notifications every 15 minutes. ",
        h("button", { type: "button", class: "ghost", onclick: () => app.changeServer() }, "Change server"),
        appVersion());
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
  add(el, await serverSettings(["reminderMinutes", "ntfyTopic"], "Your reminders and ntfy"));
  if (isAdmin()) add(el, await serverSettings(["ntfyServer", "ntfyToken"], "ntfy server (for everyone)"));
}

