// Settings as sub-pages: a list on a phone (tap in, back out), list and page side by side on a wide screen.

import { api, del, get, patch, post } from "../lib/api.js";
import { go, link } from "../lib/router.js";
import { isAdmin, state } from "../lib/store.js";
import { add, ask, autosave, fill, fmtWhen, h, icon, run, showOnce, toast } from "../lib/ui.js";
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

let hooks = { logout: async () => {}, restart: async () => {}, addAccount: async () => {}, flush: async () => {} };
export const setSettingsHooks = (h_) => { hooks = { ...hooks, ...h_ }; };

const passwordInput = (name, label, auto = "new-password") => h("label", { class: "field" }, h("span", {}, label),
  h("input", { name, type: "password", minlength: "8", required: true, autocomplete: auto }));

/** Where a sign-in came from, in a few words: the label the client gave, and the browser or app. */
function whatSignedIn(s) {
  const ua = s.agent || "";
  const app = /BountyAndroid|; wv\)/.test(ua) ? "Android app" : /BountyMac/.test(ua) ? "Mac app"
    : /python-httpx|bounty-cli/.test(ua) || s.label === "cli" ? "Command line"
    : /Firefox\//.test(ua) ? "Firefox" : /Edg\//.test(ua) ? "Edge" : /Chrome\//.test(ua) ? "Chrome" : /Safari\//.test(ua) ? "Safari" : "";
  const os = /Android/.test(ua) ? "Android" : /iPhone|iPad/.test(ua) ? "iOS" : /Mac OS X|Macintosh/.test(ua) ? "macOS"
    : /Windows/.test(ua) ? "Windows" : /Linux/.test(ua) ? "Linux" : "";
  return [app || s.label || "Sign-in", os && !app.startsWith(os) ? os : ""].filter(Boolean).join(" · ");
}

async function account(el) {
  const a = state.account;
  const name = h("input", { name: "name", value: state.me.name, required: true, autocomplete: "username", maxlength: "60" });
  const rename = h("form", { class: "row" }, name, h("button", { class: "ghost" }, "Rename"));
  rename.addEventListener("submit", run(async () => {
    await patch("/api/me", { name: name.value });
    toast("Renamed. Log in with your new name from now on.");
    await hooks.restart();
  }));
  fill(el, h("div", { class: "card" },
    h("h3", {}, state.me.name),
    h("p", { class: "muted" }, (isAdmin() ? "Admin: you add and close members. " : "") + "You earn and spend your own points."
      + (a.partner ? ` ${a.partner.name} is your accountability partner.` : "")
      + (a.partnerOf.length ? ` You're the accountability partner of ${a.partnerOf.map((m) => m.name).join(", ")}.` : "")),
    h("label", { class: "field" }, h("span", {}, "Your name (you log in with it)"), rename)));

  const pw = h("form", { class: "card fields" }, h("h3", { class: "wide" }, "Password"),
    passwordInput("current", "Current password", "current-password"), passwordInput("new", "New password"),
    passwordInput("again", "New password again"),
    h("p", { class: "muted small wide" }, "Changing it signs you out everywhere else. Forgot it? Ask the admin for a reset link."),
    h("div", { class: "row wide" }, h("button", { class: "primary" }, "Change password")));
  pw.addEventListener("submit", run(async () => {
    const d = new FormData(pw);
    if (d.get("new") !== d.get("again")) throw new Error("The two new passwords don't match.");
    await post("/api/password", { current: d.get("current"), new: d.get("new") });
    pw.reset();
    toast("Password changed. Your other sign-ins were ended.");
    await drawSessions();
  }));
  add(el, pw);

  const sessions = h("ul", { class: "plain" });
  const drawSessions = async () => {
    const ss = await get("/api/sessions");
    fill(sessions, ...ss.map((x) => h("li", {},
      h("span", { class: "grow" }, whatSignedIn(x), h("span", { class: "muted small" },
        x.current ? " · this one" : ` · last used ${fmtWhen(x.lastUsed)}`)),
      x.current ? null : h("button", { type: "button", class: "ghost small", onclick: run(async () => {
        await del(`/api/sessions/${x.id}`); toast("Signed out there"); await drawSessions();
      }) }, "Sign out"))));
  };
  await drawSessions();
  add(el, h("div", { class: "card" }, h("h3", {}, "Where you're signed in"),
    h("p", { class: "muted small" }, "A sign-in unused for 90 days ends by itself."), sessions,
    h("div", { class: "row wrap" },
      h("button", { type: "button", class: "ghost", onclick: run(async () => {
        const { ended } = await post("/api/sessions/end-others");
        toast(ended ? `Signed out of ${ended} other place${ended === 1 ? "" : "s"}` : "You weren't signed in anywhere else");
        await drawSessions();
      }) }, "Sign out everywhere else"))));

  // several people on one device: each keeps their own sign-in; switch without typing passwords again
  const accts = await get("/api/device/accounts").catch(() => []);
  add(el, h("div", { class: "card" }, h("h3", {}, "Accounts on this device"),
    accts.length > 1 ? h("ul", { class: "plain" }, accts.map((x) => h("li", {},
      h("span", { class: "grow" }, x.name, x.current ? h("span", { class: "muted small" }, " · now") : null),
      x.current ? null : h("button", { type: "button", class: "ghost small", onclick: run(async () => {
        await hooks.flush(); // captures waiting to sync belong to the account they were made in
        await post("/api/device/switch", { userId: x.id }); toast(`Switched to ${x.name}`); await hooks.restart();
      }) }, "Switch")))) : h("p", { class: "muted small" }, "Share this device? Add another account and switch between them. Notifications on this device are for the account in use."),
    h("div", { class: "row wrap" },
      h("button", { type: "button", class: "ghost", onclick: run(hooks.addAccount) }, "Add another account"),
      h("button", { type: "button", class: "ghost", onclick: run(hooks.logout) }, accts.length > 1 ? `Log out ${state.me.name}` : "Log out"))));

  add(el, await serverSettings(["timezone"], "You"));
  if (isAdmin()) add(el, await serverSettings(["publicUrl"], "Server"));

  add(el, h("div", { class: "card" }, h("h3", {}, "Leave Bounty"),
    h("p", { class: "muted" }, isAdmin()
      ? "You're the admin. Hand the role to another member (Settings › People) before you close your account."
      : "Closing your account keeps your tasks and points history, and the admin can reopen it. You can't sign in, nothing is charged, and your partner and shared projects let go of you."),
    isAdmin() ? null : h("div", { class: "row wrap" },
      h("button", { type: "button", class: "danger", onclick: run(async () => {
        const password = await ask({ title: "Close your account?", body: "Type your password to close it. The admin can reopen it.",
          input: "Your password", password: true, ok: "Close my account", danger: true });
        if (!password) return;
        await post("/api/account/close", { password });
        state.me = null;
        await hooks.restart();
      }) }, "Close my account"),
      h("button", { type: "button", class: "danger", onclick: run(async () => {
        const password = await ask({ title: "Delete your account?", body: "Only an account with no tasks, points or apps can be deleted; otherwise close it. This can't be undone.",
          input: "Your password", password: true, ok: "Delete", danger: true });
        if (!password) return;
        await api("DELETE", "/api/account", { password });
        state.me = null;
        await hooks.restart();
      }) }, "Delete my account"))));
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
      h("input", { name: k, value: s[k] ?? "", placeholder: LABELS[k][1], autocomplete: "off", list: k === "timezone" ? "zoneNames" : null,
        ...(k === "ntfyToken" ? { type: "password" } : k === "reminderMinutes" ? { type: "number", min: "0", max: "10080" } : {}) }))),
    keys.includes("timezone") ? h("datalist", { id: "zoneNames" }, (Intl.supportedValuesOf?.("timeZone") || []).map((z) => h("option", { value: z }))) : null,
    keys.includes("timezone") ? h("div", { class: "row wide" }, h("button", { type: "button", class: "ghost small", onclick: () => {
      const tz = f.elements.timezone;
      tz.value = Intl.DateTimeFormat().resolvedOptions().timeZone;
      tz.dispatchEvent(new Event("change", { bubbles: true }));
    } }, `Use this device's (${Intl.DateTimeFormat().resolvedOptions().timeZone})`)) : null,
    h("p", { class: "muted small wide" }, "Changes save as you go."));
  return autosave(f, (el) => patch("/api/settings", { [el.name]: el.name === "reminderMinutes" ? (el.value === "" ? null : Number(el.value)) : el.value }));
}

// --- your partner, your contacts, members, invites ------------------------------------------------------

async function members(el) {
  const all = await get("/api/members");
  const a = state.account;
  const others = all.filter((m) => m.id !== state.me.id && !m.disabled);
  const reachable = others.filter((m) => !m.isBlocked);
  const names = h("datalist", { id: "memberNames" }, reachable.map((m) => h("option", { value: m.name })));
  const nameInput = (label, value = "") => h("input", { list: "memberNames", "aria-label": label, placeholder: "A member's name",
    value, autocomplete: "off" });

  // partner requests to you: you decide
  fill(el, names);
  if (a.partnerRequests?.length) {
    add(el, h("div", { class: "card" }, h("h3", {}, "Asked you to be their partner"),
      h("p", { class: "muted" }, "If you accept, you'll hear when they miss a task (not ones labelled #private), and you can offer them tasks. Nothing more: no access to their lists or points."),
      h("ul", { class: "plain" }, a.partnerRequests.map((m) => h("li", {}, h("span", { class: "grow" }, m.name),
        h("button", { type: "button", class: "primary small", onclick: run(async () => {
          await post(`/api/partner/requests/${m.id}/accept`); toast(`You're ${m.name}'s partner now`); await hooks.restart();
        }) }, "Accept"),
        h("button", { type: "button", class: "ghost small", onclick: run(async () => {
          await post(`/api/partner/requests/${m.id}/decline`); toast("Declined"); await hooks.restart();
        }) }, "Decline"))))));
  }

  // your accountability partner: one other member, with no powers; they hear about what you miss
  const pick = nameInput("Your accountability partner", a.partner?.name || a.partnerPending?.name || "");
  const save = h("button", { type: "button", class: "primary", onclick: run(async () => {
    const v = pick.value.trim();
    if (v) await api("PUT", "/api/partner", { partner: v });
    else await del("/api/partner");
    toast(v ? `Asked ${v}. They become your partner when they accept.` : "You have no accountability partner now");
    await hooks.restart();
  }) }, "Save");
  add(el, h("div", { class: "card" }, h("h3", {}, "Your accountability partner"),
    h("p", { class: "muted" }, a.partner
      ? `${a.partner.name} hears when you miss a task, unless it's labelled #private. Misses on tasks they gave you come first. They can always offer you tasks, and that's all: they can't change your tasks or your points.`
      : a.partnerPending ? `You asked ${a.partnerPending.name}. They become your partner when they accept.`
        : "Nobody yet. A partner hears when you miss a task (not ones labelled #private), and can always offer you tasks. Nothing more. They have to accept."),
    h("div", { class: "row" }, pick, save,
      a.partner || a.partnerPending ? h("button", { type: "button", class: "ghost", onclick: run(async () => {
        await del("/api/partner"); toast("You have no accountability partner now"); await hooks.restart();
      }) }, a.partner ? "Drop" : "Cancel request") : null)));
  if (a.partnerOf.length) {
    add(el, h("div", { class: "card" }, h("h3", {}, "You're the partner of"),
      h("ul", { class: "plain" }, a.partnerOf.map((m) => h("li", {}, h("span", { class: "grow" }, m.name),
        h("button", { type: "button", class: "ghost small", onclick: run(async () => {
          if (!(await ask({ title: `Stop being ${m.name}'s partner?`, body: "They're told, and can ask someone else.", ok: "Stop" }))) return;
          await del(`/api/partner/of/${m.id}`); toast(`You aren't ${m.name}'s partner any more`); await hooks.restart();
        }) }, "Stop")))),
      h("p", { class: "muted small" }, h("a", { href: "#partner" }, "See what they've missed"), ".")));
  }

  // your contacts: the members who may offer you tasks (one-way: adding them doesn't let you offer to them)
  const contacts = others.filter((m) => m.isContact);
  const addPick = nameInput("Member to add");
  add(el, h("div", { class: "card" }, h("h3", {}, "Who can offer you tasks"),
    h("p", { class: "muted" }, "The members you add here can send you offers. Your partner always can. Nothing reaches your list until you accept."),
    contacts.length ? h("ul", { class: "plain" }, contacts.map((m) => h("li", {}, h("span", { class: "grow" }, m.name),
      h("button", { type: "button", class: "ghost", onclick: run(async () => {
        await del(`/api/contacts/${m.id}`); toast(`${m.name} can't offer you tasks now`); await hooks.restart();
      }) }, "Remove")))) : h("p", { class: "muted small" }, "Nobody yet."),
    h("div", { class: "row" }, addPick, h("button", { type: "button", class: "primary", onclick: run(async () => {
      if (!addPick.value.trim()) throw new Error("Type a member's name.");
      await post("/api/contacts", { member: addPick.value.trim() }); toast("Added"); await hooks.restart();
    }) }, "Add"))));

  // blocks: no ties of any kind, and they don't see you; they aren't told
  const blocked = others.filter((m) => m.isBlocked);
  const blockPick = nameInput("Member to block");
  add(el, h("div", { class: "card" }, h("h3", {}, "Blocked"),
    h("p", { class: "muted" }, "Someone you block can't ask you to be their partner, offer you tasks, share a project with you or see you focusing, and doesn't see you in the member list. Any of those between you end now. They aren't told."),
    blocked.length ? h("ul", { class: "plain" }, blocked.map((m) => h("li", {}, h("span", { class: "grow" }, m.name),
      h("button", { type: "button", class: "ghost", onclick: run(async () => {
        await del(`/api/blocks/${m.id}`); toast(`Unblocked ${m.name}`); await hooks.restart();
      }) }, "Unblock")))) : null,
    h("div", { class: "row" }, blockPick, h("button", { type: "button", class: "danger", onclick: run(async () => {
      const v = blockPick.value.trim();
      if (!v) throw new Error("Type a member's name.");
      if (!(await ask({ title: `Block ${v}?`, body: "Your partnership, contacts, shared projects and pending offers with them end.", ok: "Block", danger: true }))) return;
      await post("/api/blocks", { member: v }); toast(`Blocked ${v}`); await hooks.restart();
    }) }, "Block"))));

  if (isAdmin()) add(el, adminMembers(all));
  add(el, await joining());
  add(el, await invites());
}

const LIST = {
  all: ["Everyone", "Every member sees everyone on this server."],
  connected: ["People they're connected to", "Members see only their partner, contacts and people they share a project with. Others can be added by their exact name."],
};

function adminMembers(all) {
  const rows = all.map((m) => {
    const acts = [];
    if (m.id !== state.me.id && !m.disabled) {
      acts.push(h("button", { type: "button", class: "ghost small", onclick: run(async () => {
        const r = await post("/api/password/reset-links", { member: m.id });
        showOnce({ title: `Reset link for ${m.name}`, body: "Send it to them. It's shown only now, works once, for 24 hours, and signs them out everywhere.",
          text: location.origin + r.path });
      }) }, "Reset password"));
      acts.push(h("button", { type: "button", class: "ghost small", onclick: run(async () => {
        const password = await ask({ title: `Make ${m.name} the admin?`, body: "You become a member. Type your password to confirm.",
          input: "Your password", password: true, ok: "Hand over" });
        if (!password) return;
        await post("/api/admin/hand-over", { member: m.id, password }); toast(`${m.name} is the admin now`); await hooks.restart();
      }) }, "Make admin"));
      acts.push(h("button", { type: "button", class: "danger small", onclick: run(async () => {
        if (!(await ask({ title: `Close ${m.name}'s account?`, body: "Their data is kept and you can reopen it. They can't sign in, their apps stop, nothing is charged or sent, and their partner and shared projects let go of them.", ok: "Close account", danger: true }))) return;
        await post(`/api/members/${m.id}/close`); toast(`Closed ${m.name}'s account`); await hooks.restart();
      }) }, "Close"));
    }
    if (m.disabled) {
      acts.push(h("button", { type: "button", class: "ghost small", onclick: run(async () => {
        await post(`/api/members/${m.id}/reopen`); toast(`Reopened ${m.name}'s account`); await hooks.restart();
      }) }, "Reopen"));
    }
    if (!m.isAdmin) {
      acts.push(h("button", { type: "button", class: "danger small", onclick: run(async () => {
        if (!(await ask({ title: `Delete ${m.name}'s account?`, body: "Only an account with no tasks, points or apps of its own can be deleted. Close it otherwise.", ok: "Delete", danger: true }))) return;
        await del(`/api/members/${m.id}`); toast(`Deleted ${m.name}`); await hooks.restart();
      }) }, "Delete"));
    }
    return h("li", { class: "wrap" },
      h("span", { class: "grow" }, m.name, h("span", { class: "muted small" },
        m.isAdmin ? " · admin" : m.disabled ? " · closed" : "")),
      h("span", { class: "row wrap" }, ...acts));
  });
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
  const listPick = h("select", { "aria-label": "Who members see" },
    ...Object.entries(LIST).map(([v, [label]]) => h("option", { value: v }, label)));
  const listNote = h("p", { class: "muted small" });
  get("/api/settings").then((s) => { listPick.value = s.memberList || "all"; listNote.textContent = LIST[listPick.value][1]; }).catch(() => {});
  listPick.addEventListener("change", run(async () => {
    await patch("/api/settings", { memberList: listPick.value });
    listNote.textContent = LIST[listPick.value][1];
    toast("Saved");
  }));
  return h("div", { class: "card" }, h("h3", {}, "Members"),
    h("p", { class: "muted" }, "Everyone here has their own tasks, wallet and apps. Closing an account keeps its data; only an empty account can be deleted."),
    h("ul", { class: "plain" }, rows), f,
    h("label", { class: "field" }, h("span", {}, "Who members see in the member list"), listPick), listNote);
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

