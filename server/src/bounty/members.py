"""Members, accountability partners and contacts: who owns which data, and who hears about what.

Every person is a member with their own tasks, inbox, offers, apps and wallet (the sum of their own ledger
entries). The first account is the admin, who adds and removes members; otherwise the admin is a member too.
Others can also sign up themselves, as the admin allows (signup.py).

A member sees their own data and nobody else's. There are no reviewers and no special powers over another member.

**Partner**: any member can name another member as their accountability partner (one each; one person may be the
partner of several members). The partner is told about the member's failures, except tasks labelled `private`
(failures.py), and nothing else: no lists, no wallet, no approvals, no fines. The member can change or drop their
partner at any time; the old partner is told.

**Contacts**: the members someone has added. Only they (and the member's partner) may offer that member tasks.
Adding is one-way: adding Sam lets Sam offer you tasks, not the other way round.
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


def find(store: Store, who) -> dict:
    """A member by id or name."""
    r = None
    if isinstance(who, int) or (isinstance(who, str) and who.strip().isdigit()):
        r = get_user(store, int(who))
    if r is None and isinstance(who, str) and who.strip():
        r = store.one("SELECT * FROM users WHERE name = ?", who.strip())
    if r is None:
        raise AccessError(f"No member called {who}.", 404)
    return r


# --- partners ---------------------------------------------------------------------------------------

def partner_of(store: Store, user_id: int | None) -> int | None:
    if user_id is None:
        return None
    r = store.one("SELECT partner_id FROM partners WHERE user_id = ?", user_id)
    return r["partner_id"] if r else None


def partnered_ids(store: Store, partner_id: int) -> list[int]:
    """The members who chose `partner_id` as their partner."""
    return [r["user_id"] for r in store.all("SELECT user_id FROM partners WHERE partner_id = ? ORDER BY user_id",
                                            partner_id)]


def partnered(store: Store, partner_id: int) -> list[dict]:
    return [brief(r) for r in store.all(
        "SELECT u.* FROM partners p JOIN users u ON u.id = p.user_id WHERE p.partner_id = ? ORDER BY u.id",
        partner_id)]


def set_partner(store: Store, user: dict, who) -> dict | None:
    """Name `who` (an id or a name) as the user's partner, or drop the partner with None."""
    old = partner_of(store, user["id"])
    new = find(store, who)["id"] if who not in (None, "") else None
    if new == user["id"]:
        raise AccessError("You can't be your own partner.", 400)
    if new == old:
        return brief(get_user(store, new)) if new else None
    with store.tx():
        store.run("DELETE FROM partners WHERE user_id = ?", user["id"])
        if new is not None:
            store.run("INSERT INTO partners (user_id, partner_id, created) VALUES (?, ?, ?)", user["id"], new, iso())
    if old is not None:
        notify.send(store, old, f"{user['name']} has a new accountability partner" if new else
                    f"{user['name']} stopped sharing with you", "You won't hear about their tasks any more.", "/#partner")
    if new is not None:
        notify.send(store, new, f"{user['name']} chose you as their accountability partner",
                    "You'll hear when they miss a task (not their private ones).", "/#partner")
    return brief(get_user(store, new)) if new else None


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
    m = find(store, who)
    if m["id"] == user["id"]:
        raise AccessError("You can't add yourself.", 400)
    store.run("INSERT OR IGNORE INTO contacts (user_id, contact_id, created) VALUES (?, ?, ?)", user["id"], m["id"], iso())
    return contacts(store, user)


def remove_contact(store: Store, user: dict, who) -> list[dict]:
    m = find(store, who)
    store.run("DELETE FROM contacts WHERE user_id = ? AND contact_id = ?", user["id"], m["id"])
    return contacts(store, user)


def may_offer(store: Store, sender_id: int, to: int) -> bool:
    """May `sender_id` offer `to` a task? Only if `to` added them, or chose them as partner."""
    return bool(store.one("SELECT 1 FROM contacts WHERE user_id = ? AND contact_id = ?", to, sender_id)) \
        or partner_of(store, to) == sender_id


def connected(store: Store, a: int, b: int) -> bool:
    """Do `a` and `b` know each other here: a contact either way, a partner either way, or a shared project? Who may
    see that the other is focusing, and join them (work.py)."""
    if a == b:
        return True
    if store.one("SELECT 1 FROM contacts WHERE (user_id = ? AND contact_id = ?) OR (user_id = ? AND contact_id = ?)",
                 a, b, b, a) or partner_of(store, a) == b or partner_of(store, b) == a:
        return True
    from .sharing import co_members
    return co_members(store, a, b)


def connections(store: Store, user_id: int) -> list[int]:
    return [r["id"] for r in store.all("SELECT id FROM users WHERE id != ? ORDER BY id", user_id)
            if connected(store, user_id, r["id"])]


# --- the member list (admin) -----------------------------------------------------------------------

def member_dict(store: Store, r, viewer: dict | None = None) -> dict:
    out = {"id": r["id"], "name": r["name"], "role": r["role"], "isAdmin": r["role"] == "admin",
           "created": r["created"]}
    if viewer is not None and r["id"] != viewer["id"]:
        out["canOffer"] = may_offer(store, viewer["id"], r["id"])  # they added you: you may offer them tasks
        out["isContact"] = bool(store.one("SELECT 1 FROM contacts WHERE user_id = ? AND contact_id = ?",
                                          viewer["id"], r["id"]))
        out["connected"] = connected(store, viewer["id"], r["id"])  # may see your focus sessions, and join
    return out


def list_members(store: Store, viewer: dict | None = None) -> list[dict]:
    return [member_dict(store, r, viewer) for r in store.all("SELECT * FROM users ORDER BY id")]


def _admin(user: dict) -> None:
    if user.get("role") != "admin":
        raise AccessError("Only the admin adds and removes members.")


def add(store: Store, admin: dict, name: str, password: str) -> dict:
    _admin(admin)
    u = create_user(store, name, "member", password)
    return member_dict(store, get_user(store, u["id"]))


def remove(store: Store, admin: dict, member_id: int) -> None:
    """Remove a member's account. Someone with their own data can't be removed: the ledger is append-only."""
    _admin(admin)
    r = get_user(store, member_id)
    if not r:
        raise AccessError("No such member.", 404)
    if r["role"] == "admin":
        raise AccessError("The admin can't be removed.", 409)
    for table, what in (("entries", "points history"), ("tasks", "tasks"), ("apps", "paired apps"),
                        ("inbox", "inbox items"), ("offers", "offers"), ("failures", "missed tasks"),
                        ("posts", "board posts")):
        if store.one(f"SELECT 1 FROM {table} WHERE user_id = ?", member_id):
            raise AccessError(f"{r['name']} has {what} of their own, which would be lost.", 409)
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
    p = partner_of(store, user["id"])
    return {"user": user, "hasPartner": p is not None, "isAdmin": user["role"] == "admin",
            "partner": brief(get_user(store, p)) if p else None, "partnerOf": partnered(store, user["id"])}
