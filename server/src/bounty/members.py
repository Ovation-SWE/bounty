"""Members and reviewers: who owns which data, and who may see it.

Every person is a member with their own tasks, inbox, offers, apps and wallet (the sum of their own ledger
entries). The first account is the admin, who adds and removes members; otherwise the admin is a member too.
Others can also sign up themselves, as the admin allows (signup.py).

Any member can name another member as their **reviewer** (one each; one person may review several members).
The reviewer approves or rejects what the member checks off, decides their change requests, gives bonuses and
fines, and is the only one who can attach a penalty to an offer for them. A member sees their own data; a
reviewer also sees (reads, reviews) the data of the members they review. Nobody sees anything else.
"""

from .auth import create_user
from .db import Store, iso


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


def reviewer_of(store: Store, user_id: int | None) -> int | None:
    if user_id is None:
        return None
    r = store.one("SELECT reviewer_id FROM reviewers WHERE user_id = ?", user_id)
    return r["reviewer_id"] if r else None


def has_reviewer(store: Store, user_id: int | None) -> bool:
    return reviewer_of(store, user_id) is not None


def reviewee_ids(store: Store, reviewer_id: int) -> list[int]:
    return [r["user_id"] for r in store.all("SELECT user_id FROM reviewers WHERE reviewer_id = ? ORDER BY user_id",
                                            reviewer_id)]


def reviewees(store: Store, reviewer_id: int) -> list[dict]:
    return [brief(r) for r in store.all(
        "SELECT u.* FROM reviewers r JOIN users u ON u.id = r.user_id WHERE r.reviewer_id = ? ORDER BY u.id",
        reviewer_id)]


def reviews(store: Store, reviewer_id: int, user_id: int | None) -> bool:
    return user_id is not None and reviewer_id != user_id and reviewer_of(store, user_id) == reviewer_id


def can_view(store: Store, viewer: dict, user_id: int | None) -> bool:
    return user_id is not None and (user_id == viewer["id"] or reviews(store, viewer["id"], user_id))


def target(store: Store, viewer: dict, member: int | None) -> int:
    """The member a request is about: `member` (a user id) if the viewer may see their data, else the viewer."""
    if member is None or member == viewer["id"]:
        return viewer["id"]
    if not reviews(store, viewer["id"], member):
        raise AccessError("You can only see your own lists and those of the members you review.")
    return member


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


# --- the member list (admin) -----------------------------------------------------------------------

def member_dict(store: Store, r) -> dict:
    rev = reviewer_of(store, r["id"])
    return {"id": r["id"], "name": r["name"], "role": r["role"], "isAdmin": r["role"] == "admin",
            "reviewer": brief(get_user(store, rev)) if rev else None, "created": r["created"]}


def list_members(store: Store) -> list[dict]:
    return [member_dict(store, r) for r in store.all("SELECT * FROM users ORDER BY id")]


def _admin(user: dict) -> None:
    if user.get("role") != "admin":
        raise AccessError("Only the admin adds and removes members.")


def add(store: Store, admin: dict, name: str, password: str) -> dict:
    _admin(admin)
    u = create_user(store, name, "member", password)
    return member_dict(store, get_user(store, u["id"]))


def _check_nothing_waits(store: Store, member_id: int, reviewer_id: int) -> None:
    """A reviewer can't be dropped while their decisions are pending: that would be a way out of a review."""
    who, rev = name_of(store, member_id), name_of(store, reviewer_id)
    if store.one("SELECT 1 FROM tasks WHERE user_id = ? AND status = 'done'", member_id):
        raise AccessError(f"Tasks of {who} are still waiting for {rev}'s review.", 409)
    if store.one("SELECT 1 FROM changes WHERE user_id = ? AND status = 'pending'", member_id):
        raise AccessError(f"Change requests of {who} are still waiting for {rev}'s decision.", 409)


def remove(store: Store, admin: dict, member_id: int) -> None:
    """Remove a member's account. Someone with their own data can't be removed: the ledger is append-only."""
    _admin(admin)
    r = get_user(store, member_id)
    if not r:
        raise AccessError("No such member.", 404)
    if r["role"] == "admin":
        raise AccessError("The admin can't be removed.", 409)
    for table, what in (("entries", "points history"), ("tasks", "tasks"), ("apps", "paired apps"),
                        ("inbox", "inbox items"), ("offers", "offers")):
        if store.one(f"SELECT 1 FROM {table} WHERE user_id = ?", member_id):
            raise AccessError(f"{r['name']} has {what} of their own, which would be lost.", 409)
    for reviewee in reviewee_ids(store, member_id):
        _check_nothing_waits(store, reviewee, member_id)
    with store.tx():
        store.run("UPDATE tasks SET created_by = NULL WHERE created_by = ?", member_id)
        store.run("DELETE FROM invites WHERE user_id = ?", member_id)
        store.run("DELETE FROM join_links WHERE user_id = ?", member_id)
        store.run("UPDATE join_links SET used_by = NULL WHERE used_by = ?", member_id)
        store.run("DELETE FROM changes WHERE user_id = ?", member_id)
        store.run("UPDATE pairs SET user_id = NULL WHERE user_id = ?", member_id)
        store.run("DELETE FROM users WHERE id = ?", member_id)


# --- reviewer links (each member, for themselves) ---------------------------------------------------

def set_reviewer(store: Store, user: dict, who) -> dict | None:
    """Name `who` (an id or a name) as the user's reviewer, or clear it with None."""
    old = reviewer_of(store, user["id"])
    new = find(store, who)["id"] if who not in (None, "") else None
    if new == user["id"]:
        raise AccessError("You can't review yourself.", 400)
    if new == old:
        return brief(get_user(store, new)) if new else None
    if old is not None:
        _check_nothing_waits(store, user["id"], old)
    with store.tx():
        store.run("DELETE FROM reviewers WHERE user_id = ?", user["id"])
        if new is not None:
            store.run("INSERT INTO reviewers (user_id, reviewer_id, created) VALUES (?, ?, ?)", user["id"], new, iso())
    return brief(get_user(store, new)) if new else None


def me(store: Store, user: dict) -> dict:
    rev = reviewer_of(store, user["id"])
    return {"user": user, "hasPartner": rev is not None, "isAdmin": user["role"] == "admin",
            "reviewer": brief(get_user(store, rev)) if rev else None, "reviewees": reviewees(store, user["id"])}
