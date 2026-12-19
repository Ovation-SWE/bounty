"""Members, accountability partners and contacts: who owns which data, and who hears about what.

Every person is a member with their own tasks, inbox, offers, apps and wallet (the sum of their own ledger
entries). The first account is the admin, who adds and removes members; otherwise the admin is a member too.
Others can also sign up themselves, as the admin allows (signup.py).

A member sees their own data and nobody else's. There are no reviewers and no special powers over another member.

**Partner**: any member can name another member as their accountability partner (one each; one person may be the
partner of several members). The partner is told about the member's failures, except tasks labelled `private`
(failures.py), and nothing else: no lists, no wallet, no approvals, no fines. The member can change or drop their
partner at any time; the old partner is told.

A partner must agree: naming someone sends them a request, and they become your partner only when they accept. They
can decline, or stop being your partner later; you're told either way.

**Contacts**: the members someone has added. Only they (and the member's partner) may offer that member tasks.
Adding is one-way: adding Sam lets Sam offer you tasks, not the other way round.

**Blocks**: blocking someone ends any partnership and contact between you, takes each of you out of the other's
shared projects and cancels pending offers between you. From then on neither of you can name the other as partner,
offer the other tasks, share a project with them or see them focusing; they no longer see you in the member list.
They aren't told.

**Member list**: the admin's `memberList` setting is `all` (everyone sees everyone, the default) or `connected`
(a member sees only the people they're connected to; others can still be added by their exact name). Closed
accounts (accounts.py) are shown only to the admin.
"""

from .auth import create_user
from .db import Store, iso
from . import notify


class AccessError(ValueError):
    def __init__(self, message: str, status: int = 403):
        super().__init__(message)
        self.status = status


def brief(row) -> dict:
    return {"id": row["id"], "name": row["name"]}


def get_user(store: Store, user_id: int | None):
    return store.one("SELECT * FROM users WHERE id = ?", user_id) if user_id is not None else None


def name_of(store: Store, user_id: int | None) -> str:
    r = get_user(store, user_id)
    return r["name"] if r else "someone"


def can_view(store: Store, viewer: dict, user_id: int | None) -> bool:
    return user_id is not None and user_id == viewer["id"]


def target(store: Store, viewer: dict, member: int | None) -> int:
    """The member a request is about. Always the viewer: `member` is accepted only when it names them."""
    if member is None or member == viewer["id"]:
        return viewer["id"]
    raise AccessError("You can only see your own lists.")


def find(store: Store, who, viewer: dict | None = None) -> dict:
    """A member by id or name. With `viewer`, only someone the viewer may reach: an open account that hasn't
    blocked them (and isn't blocked by them), else "no member called ...", so a block isn't given away."""
    r = None
    if isinstance(who, int) or (isinstance(who, str) and who.strip().isdigit()):
        r = get_user(store, int(who))
    if r is None and isinstance(who, str) and who.strip():
        r = store.one("SELECT * FROM users WHERE name = ?", " ".join(who.split()))
    if r is not None and viewer is not None and r["id"] != viewer["id"] and (
            r["disabled"] or blocked_either(store, viewer["id"], r["id"])):
        r = None
    if r is None:
        raise AccessError(f"No member called {who}.", 404)
    return r


# --- partners ---------------------------------------------------------------------------------------

def partner_of(store: Store, user_id: int | None) -> int | None:
    """The member's accepted partner."""
    if user_id is None:
        return None
    r = store.one("SELECT partner_id FROM partners WHERE user_id = ? AND accepted IS NOT NULL", user_id)
    return r["partner_id"] if r else None


def pending_partner(store: Store, user_id: int) -> int | None:
    """Whom the member asked to be their partner, while they haven't answered."""
    r = store.one("SELECT partner_id FROM partners WHERE user_id = ? AND accepted IS NULL", user_id)
    return r["partner_id"] if r else None


def partnered_ids(store: Store, partner_id: int) -> list[int]:
    """The members who chose `partner_id` as their partner, and were accepted."""
    return [r["user_id"] for r in store.all("SELECT user_id FROM partners WHERE partner_id = ? AND accepted IS NOT NULL"
                                            " ORDER BY user_id", partner_id)]


def partnered(store: Store, partner_id: int) -> list[dict]:
    return [brief(r) for r in store.all(
        "SELECT u.* FROM partners p JOIN users u ON u.id = p.user_id WHERE p.partner_id = ? AND p.accepted IS NOT NULL"
        " ORDER BY u.id", partner_id)]


def partner_requests(store: Store, partner_id: int) -> list[dict]:
    """The members asking `partner_id` to be their partner."""
    return [{**brief(r), "asked": r["created"]} for r in store.all(
        "SELECT u.*, p.created FROM partners p JOIN users u ON u.id = p.user_id WHERE p.partner_id = ?"
        " AND p.accepted IS NULL ORDER BY p.created", partner_id)]


def set_partner(store: Store, user: dict, who) -> dict | None:
    """Ask `who` (an id or a name) to be the user's partner, or drop the partner (or the request) with None. The old
    partner is let go at once; the new one becomes the partner when they accept."""
    row = store.one("SELECT * FROM partners WHERE user_id = ?", user["id"])
    old = row["partner_id"] if row else None
    new = find(store, who, user)["id"] if who not in (None, "") else None
    if new == user["id"]:
        raise AccessError("You can't be your own partner.", 400)
    if new == old:
        return brief(get_user(store, new)) if new else None
    stamp = iso()
    with store.tx():
        store.run("DELETE FROM partners WHERE user_id = ?", user["id"])
        if new is not None:
            store.run("INSERT INTO partners (user_id, partner_id, created, accepted) VALUES (?, ?, ?, NULL)",
                      user["id"], new, stamp)
    if old is not None and row["accepted"]:
        notify.send(store, old, f"{user['name']} has a new accountability partner" if new else
                    f"{user['name']} stopped sharing with you", "You won't hear about their tasks any more.", "/#partner")
    if new is not None:
        notify.send(store, new, f"{user['name']} asked you to be their accountability partner",
                    "If you accept, you'll hear when they miss a task (not their private ones). Nothing more.",
                    "/#settings/members")
    return brief(get_user(store, new)) if new else None


def answer_partner(store: Store, user: dict, who, accept: bool) -> dict:
    """Accept or decline `who`'s request to be their partner."""
    m = find(store, who)
    if not store.one("SELECT 1 FROM partners WHERE user_id = ? AND partner_id = ? AND accepted IS NULL", m["id"], user["id"]):
        raise AccessError(f"{m['name']} hasn't asked you to be their partner.", 404)
    if accept:
        store.run("UPDATE partners SET accepted = ? WHERE user_id = ? AND partner_id = ?", iso(), m["id"], user["id"])
        notify.send(store, m["id"], f"{user['name']} is your accountability partner now",
                    "They'll hear when you miss a task, unless it's labelled #private.", "/#settings/members")
    else:
        store.run("DELETE FROM partners WHERE user_id = ? AND partner_id = ?", m["id"], user["id"])
        notify.send(store, m["id"], f"{user['name']} won't be your accountability partner",
                    "You can ask someone else in Settings › People.", "/#settings/members")
    return me(store, user)


def stop_partnering(store: Store, user: dict, who) -> dict:
    """Stop being `who`'s partner. They're told."""
    m = find(store, who)
    if not store.run("DELETE FROM partners WHERE user_id = ? AND partner_id = ? AND accepted IS NOT NULL",
                     m["id"], user["id"]).rowcount:
        raise AccessError(f"You aren't {m['name']}'s partner.", 404)
    notify.send(store, m["id"], f"{user['name']} stopped being your accountability partner",
                "Nobody hears about your missed tasks now. You can ask someone else in Settings › People.",
                "/#settings/members")
    return me(store, user)


# --- contacts ---------------------------------------------------------------------------------------

def contact_ids(store: Store, user_id: int) -> list[int]:
    return [r["contact_id"] for r in store.all("SELECT contact_id FROM contacts WHERE user_id = ? ORDER BY contact_id",
                                               user_id)]


def contacts(store: Store, user: dict) -> list[dict]:
    """The members you added: they may offer you tasks. Your partner may too, added or not."""
    return [{**brief(r), "added": r["created"]} for r in store.all(
        "SELECT u.*, c.created FROM contacts c JOIN users u ON u.id = c.contact_id WHERE c.user_id = ? ORDER BY u.name",
        user["id"])]


def add_contact(store: Store, user: dict, who) -> list[dict]:
    m = find(store, who, user)
    if m["id"] == user["id"]:
        raise AccessError("You can't add yourself.", 400)
    store.run("INSERT OR IGNORE INTO contacts (user_id, contact_id, created) VALUES (?, ?, ?)", user["id"], m["id"], iso())
    return contacts(store, user)


def remove_contact(store: Store, user: dict, who) -> list[dict]:
    m = find(store, who)
    store.run("DELETE FROM contacts WHERE user_id = ? AND contact_id = ?", user["id"], m["id"])
    return contacts(store, user)


def may_offer(store: Store, sender_id: int, to: int) -> bool:
    """May `sender_id` offer `to` a task? Only if `to` added them, or chose them as partner, and neither blocked the
    other."""
    if blocked_either(store, sender_id, to):
        return False
    return bool(store.one("SELECT 1 FROM contacts WHERE user_id = ? AND contact_id = ?", to, sender_id)) \
        or partner_of(store, to) == sender_id


def connected(store: Store, a: int, b: int) -> bool:
    """Do `a` and `b` know each other here: a contact either way, a partner either way, or a shared project? Who may
    see that the other is focusing, and join them (work.py)."""
    if a == b:
        return True
    if blocked_either(store, a, b):
        return False
    if store.one("SELECT 1 FROM contacts WHERE (user_id = ? AND contact_id = ?) OR (user_id = ? AND contact_id = ?)",
                 a, b, b, a) or partner_of(store, a) == b or partner_of(store, b) == a:
        return True
    from .sharing import co_members
    return co_members(store, a, b)


def connections(store: Store, user_id: int) -> list[int]:
    return [r["id"] for r in store.all("SELECT id FROM users WHERE id != ? ORDER BY id", user_id)
            if connected(store, user_id, r["id"])]


# --- blocks -----------------------------------------------------------------------------------------

def blocked_either(store: Store, a: int, b: int) -> bool:
    return a != b and bool(store.one("SELECT 1 FROM blocks WHERE (user_id = ? AND blocked_id = ?)"
                                     " OR (user_id = ? AND blocked_id = ?)", a, b, b, a))


def blocks(store: Store, user: dict) -> list[dict]:
    return [{**brief(r), "blocked": r["created"]} for r in store.all(
        "SELECT u.*, b.created FROM blocks b JOIN users u ON u.id = b.blocked_id WHERE b.user_id = ? ORDER BY u.name",
        user["id"])]


def block(store: Store, user: dict, who) -> list[dict]:
    """Block `who`: undo every tie between you (see the module's notes). They aren't told."""
    m = find(store, who)
    if m["id"] == user["id"]:
        raise AccessError("You can't block yourself.", 400)
    a, b = user["id"], m["id"]
    from . import sharing
    with store.tx():
        store.run("INSERT OR IGNORE INTO blocks (user_id, blocked_id, created) VALUES (?, ?, ?)", a, b, iso())
        store.run("DELETE FROM partners WHERE (user_id = ? AND partner_id = ?) OR (user_id = ? AND partner_id = ?)",
                  a, b, b, a)
        store.run("DELETE FROM contacts WHERE (user_id = ? AND contact_id = ?) OR (user_id = ? AND contact_id = ?)",
                  a, b, b, a)
        store.run("UPDATE offers SET status = 'withdrawn', decided_at = ? WHERE status = 'pending' AND"
                  " ((user_id = ? AND from_user_id = ?) OR (user_id = ? AND from_user_id = ?))", iso(), a, b, b, a)
    for owner, other in ((a, b), (b, a)):
        for p in store.all("SELECT p.id FROM projects p JOIN project_members m ON m.project_id = p.id"
                           " WHERE p.user_id = ? AND m.user_id = ?", owner, other):
            sharing.leave(store, p["id"], other)
    return blocks(store, user)


def unblock(store: Store, user: dict, who) -> list[dict]:
    m = find(store, who)
    store.run("DELETE FROM blocks WHERE user_id = ? AND blocked_id = ?", user["id"], m["id"])
    return blocks(store, user)


# --- the member list ---------------------------------------------------------------------------------

LIST_MODES = ("all", "connected")


def list_mode(store: Store) -> str:
    m = store.setting("memberList")
    return m if m in LIST_MODES else "all"


def member_dict(store: Store, r, viewer: dict | None = None) -> dict:
    out = {"id": r["id"], "name": r["name"], "role": r["role"], "isAdmin": r["role"] == "admin",
           "created": r["created"]}
    if viewer is not None and viewer.get("role") == "admin":
        out["disabled"] = r["disabled"]  # closed (accounts.py): only the admin sees closed accounts
    if viewer is not None and r["id"] != viewer["id"]:
        out["canOffer"] = may_offer(store, viewer["id"], r["id"])  # they added you: you may offer them tasks
        out["isContact"] = bool(store.one("SELECT 1 FROM contacts WHERE user_id = ? AND contact_id = ?",
                                          viewer["id"], r["id"]))
        out["connected"] = connected(store, viewer["id"], r["id"])  # may see your focus sessions, and join
        out["isBlocked"] = bool(store.one("SELECT 1 FROM blocks WHERE user_id = ? AND blocked_id = ?",
                                          viewer["id"], r["id"]))
    return out


def _listed(store: Store, r, viewer: dict | None, mode: str) -> bool:
    if viewer is None or viewer.get("role") == "admin" or r["id"] == viewer["id"]:
        return True
    if r["disabled"] or store.one("SELECT 1 FROM blocks WHERE user_id = ? AND blocked_id = ?", r["id"], viewer["id"]):
        return False
    if mode == "all":
        return True
    v = viewer["id"]
    return (connected(store, v, r["id"])
            or bool(store.one("SELECT 1 FROM blocks WHERE user_id = ? AND blocked_id = ?", v, r["id"]))
            or bool(store.one("SELECT 1 FROM partners WHERE (user_id = ? AND partner_id = ?) OR (user_id = ? AND"
                              " partner_id = ?)", v, r["id"], r["id"], v)))


def list_members(store: Store, viewer: dict | None = None) -> list[dict]:
    mode = list_mode(store)
    return [member_dict(store, r, viewer) for r in store.all("SELECT * FROM users ORDER BY id")
            if _listed(store, r, viewer, mode)]


def _admin(user: dict) -> None:
    if user.get("role") != "admin":
        raise AccessError("Only the admin adds and removes members.")


def add(store: Store, admin: dict, name: str, password: str) -> dict:
    _admin(admin)
    u = create_user(store, name, "member", password)
    return member_dict(store, get_user(store, u["id"]))


def remove(store: Store, admin: dict, member_id: int) -> None:
    """Remove a member's account. Someone with their own data can't be removed: the ledger is append-only. Close
    their account instead (accounts.py)."""
    _admin(admin)
    r = get_user(store, member_id)
    if not r:
        raise AccessError("No such member.", 404)
    erase(store, r)


def erase(store: Store, r) -> None:
    """Delete an account that has no data of its own."""
    member_id = r["id"]
    if r["role"] == "admin":
        raise AccessError("The admin can't be removed. Hand the admin role to someone else first.", 409)
    for table, what in (("entries", "points history"), ("tasks", "tasks"), ("apps", "paired apps"),
                        ("inbox", "inbox items"), ("offers", "offers"), ("failures", "missed tasks"),
                        ("posts", "board posts")):
        if store.one(f"SELECT 1 FROM {table} WHERE user_id = ?", member_id):
            raise AccessError(f"{r['name']} has {what} of their own, which would be lost. Close the account"
                              " instead: it keeps the data.", 409)
    with store.tx():
        store.run("UPDATE tasks SET created_by = NULL WHERE created_by = ?", member_id)
        store.run("UPDATE posts SET status = 'withdrawn', decided_at = ? WHERE status = 'open' AND project_id IN"
                  " (SELECT id FROM projects WHERE user_id = ?)", iso(), member_id)  # their projects go with them
        store.run("DELETE FROM invites WHERE user_id = ?", member_id)
        store.run("DELETE FROM join_links WHERE user_id = ?", member_id)
        store.run("UPDATE join_links SET used_by = NULL WHERE used_by = ?", member_id)
        store.run("DELETE FROM changes WHERE user_id = ?", member_id)
        store.run("UPDATE pairs SET user_id = NULL WHERE user_id = ?", member_id)
        store.run("DELETE FROM users WHERE id = ?", member_id)  # partners and contacts rows cascade


def me(store: Store, user: dict) -> dict:
    """`partner`: your partner (accepted); `partnerPending`: whom you asked, while they haven't answered;
    `partnerRequests`: who asked you; `partnerOf`: whose partner you are."""
    p = partner_of(store, user["id"])
    asked = pending_partner(store, user["id"])
    return {"user": user, "hasPartner": p is not None, "isAdmin": user["role"] == "admin",
            "partner": brief(get_user(store, p)) if p else None,
            "partnerPending": brief(get_user(store, asked)) if asked else None,
            "partnerRequests": partner_requests(store, user["id"]),
            "partnerOf": partnered(store, user["id"])}
