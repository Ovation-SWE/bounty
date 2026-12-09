"""Offers: someone proposes a task to a member, who accepts or declines.

    pending --(recipient accepts)--> accepted   (a normal open task now exists on their list)
            --(recipient declines)-> declined
            --(sender withdraws, members only)-> withdrawn

Who can offer:
    any member                   from their account, to another member ("assign"). Only the recipient's
                                 reviewer may attach a penalty.
    anyone else                  through an invite link a member made (a bty_inv_ token, no account); the offer
                                 goes to that member, never with a penalty
An offer costs the recipient nothing until accepted. Accepting is their only gate, so a sender's points are
a suggestion: the recipient can change the points or due time when accepting. Offers never touch the
ledger or the task list until then.
"""

import hashlib
import json
import secrets

from . import members, notify, tasks
from .db import Store, iso, points
from .tasks import TaskError

INVITE_PREFIX = "bty_inv_"
FIELDS = ("title", "notes", "points", "penalty", "project", "tags", "due")
MAX_PENDING_PER_INVITE = 20


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def to_dict(r) -> dict:
    return {
        "id": r["id"], "from": r["from_name"], "fromPartner": r["from_user_id"] is not None,
        "title": r["title"], "notes": r["notes"], "points": points(r["points"]), "penalty": points(r["penalty"]),
        "project": r["project"], "tags": json.loads(r["tags"]), "due": r["due"], "status": r["status"],
        "taskId": r["task_id"], "declineNote": r["decline_note"], "created": r["created"],
        "decidedAt": r["decided_at"], "fromUserId": r["from_user_id"], "toUserId": r["user_id"],
    }


def _row(store: Store, offer_id: int):
    r = store.one("SELECT * FROM offers WHERE id = ?", offer_id)
    if not r:
        raise TaskError(f"No offer #{offer_id}.", 404)
    return r


def _visible(store: Store, user: dict, offer_id: int):
    """An offer its recipient, its sender or the recipient's reviewer may see."""
    r = store.one("SELECT * FROM offers WHERE id = ?", offer_id)
    if not r or not (r["from_user_id"] == user["id"] or members.can_view(store, user, r["user_id"])):
        raise TaskError(f"No offer #{offer_id}.", 404)
    return r


# --- invites (each member's own) -------------------------------------------------------------------

def invite_dict(r) -> dict:
    return {"id": r["id"], "label": r["label"], "created": r["created"], "revoked": bool(r["revoked"])}


def create_invite(store: Store, user: dict, label: str) -> dict:
    label = label.strip()[:60]
    if not label:
        raise TaskError("Name the link, e.g. who it's for.")
    token = INVITE_PREFIX + secrets.token_urlsafe(24)
    cur = store.run("INSERT INTO invites (user_id, label, token_hash, created) VALUES (?, ?, ?, ?)",
                    user["id"], label, _hash(token), iso())
    return {**invite_dict(store.one("SELECT * FROM invites WHERE id = ?", cur.lastrowid)),
            "token": token, "path": f"/offer.html#{token}"}


def list_invites(store: Store, user: dict) -> list[dict]:
    return [invite_dict(r) for r in store.all("SELECT * FROM invites WHERE user_id = ? ORDER BY id DESC", user["id"])]


def revoke_invite(store: Store, user: dict, invite_id: int) -> None:
    if not store.run("UPDATE invites SET revoked = 1 WHERE id = ? AND user_id = ?", invite_id, user["id"]).rowcount:
        raise TaskError("No such invite link.", 404)


def invite_for(store: Store, token: str):
    if not token.startswith(INVITE_PREFIX):
        return None
    return store.one("SELECT * FROM invites WHERE token_hash = ? AND revoked = 0", _hash(token))


# --- sending ---------------------------------------------------------------------------------------

def _create(store: Store, data: dict, *, to: int, from_name: str, user_id: int | None, invite_id: int | None,
            idem_key: str | None) -> dict:
    data = {k: v for k, v in data.items() if k not in ("name", "idem_key", "to")}
    unknown = set(data) - set(FIELDS)
    if unknown:
        raise TaskError(f"Can't offer {', '.join(sorted(unknown))}. An offer has {', '.join(FIELDS)}.")
    if data.get("penalty") not in (None, 0) and (user_id is None or not members.reviews(store, user_id, to)):
        raise TaskError(f"Only {members.name_of(store, to)}'s reviewer can attach a penalty.", 403)
    d = tasks._clean(data, partial=False)
    penalty = d.get("penalty") or 0
    with store.tx():
        if idem_key:
            seen = store.one("SELECT * FROM offers WHERE idem_key = ?", idem_key[:100])
            if seen:
                if (seen["user_id"], seen["from_user_id"], seen["invite_id"]) != (to, user_id, invite_id):
                    raise TaskError("That idem_key was already used for another offer.", 409)
                return to_dict(seen)
        if invite_id is not None:
            n = store.one("SELECT COUNT(*) AS n FROM offers WHERE invite_id = ? AND status = 'pending'", invite_id)["n"]
            if n >= MAX_PENDING_PER_INVITE:
                raise TaskError("Too many offers are waiting on this link. Try again once some are answered.", 429)
        cur = store.run(
            "INSERT INTO offers (user_id, from_name, from_user_id, invite_id, title, notes, points, penalty, project,"
            " tags, due, idem_key, created) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            to, from_name, user_id, invite_id, d["title"], d.get("notes", ""), d["points"], penalty,
            d.get("project", ""), d.get("tags", "[]"), d.get("due"), idem_key[:100] if idem_key else None, iso())
    offer = to_dict(_row(store, cur.lastrowid))
    pts = f"{offer['points']:g} points" + (f", -{offer['penalty']:g} if missed" if penalty else "")
    notify.send(store, to, f"Offer from {from_name}: {offer['title']}", pts, "/#offers")
    return offer


def recipient(store: Store, user: dict, to) -> int:
    """Who an offer is for: `to` (an id or a name), or, when it's left out, the one member the sender reviews."""
    if to in (None, ""):
        reviewees = members.reviewee_ids(store, user["id"])
        if len(reviewees) != 1:
            raise TaskError("Say who the offer is for (`to`: a member's id or name).")
        return reviewees[0]
    try:
        return members.find(store, to)["id"]
    except members.AccessError as e:
        raise TaskError(str(e), 404) from None


def from_member(store: Store, user: dict, data: dict) -> dict:
    to = recipient(store, user, data.get("to"))
    if to == user["id"]:
        raise TaskError("Offers are for other members. Add your own with a task.", 403)
    return _create(store, data, to=to, from_name=user["name"], user_id=user["id"], invite_id=None,
                   idem_key=data.get("idem_key"))


def from_guest(store: Store, invite, data: dict) -> dict:
    name = str(data.get("name") or "").strip()[:60]
    if not name:
        raise TaskError("Say who you are, so they know who the offer is from.")
    return _create(store, data, to=invite["user_id"], from_name=name, user_id=None, invite_id=invite["id"],
                   idem_key=data.get("idem_key"))


# --- answering -------------------------------------------------------------------------------------

def list_offers(store: Store, user: dict, status: str | None = None, member: int | None = None) -> list[dict]:
    """Offers to `member` (yourself or someone you review); without it, offers to you and the ones you sent."""
    if member is not None:
        sql, args = "SELECT * FROM offers WHERE user_id = ?", [members.target(store, user, member)]
    else:
        sql, args = "SELECT * FROM offers WHERE (user_id = ? OR from_user_id = ?)", [user["id"], user["id"]]
    if status:
        sql += " AND status = ?"
        args.append(status)
    sql += " ORDER BY CASE status WHEN 'pending' THEN 0 ELSE 1 END, id DESC LIMIT 200"
    return [to_dict(r) for r in store.all(sql, *args)]


def _answerable(store: Store, user: dict, offer_id: int, verb: str):
    r = _visible(store, user, offer_id)
    if r["user_id"] != user["id"]:
        raise TaskError(f"Only the member it was offered to {verb} it.", 403)
    if r["status"] != "pending":
        raise TaskError(f"This offer was already {r['status']}.", 409)
    return r


def accept(store: Store, user: dict, offer_id: int, changes: dict | None = None) -> dict:
    changes = changes or {}
    if set(changes) - {"points", "due"}:
        raise TaskError("When accepting you can only change the points or the due time.")
    with store.tx():
        r = _answerable(store, user, offer_id, "accepts")
        d = {"title": r["title"], "notes": r["notes"], "points": points(r["points"]), "project": r["project"],
             "tags": json.loads(r["tags"]), "due": r["due"], **changes}
        d = tasks._clean(d, partial=False)
        task_id = tasks.insert(store, r["user_id"], d, r["penalty"], r["from_user_id"], offered_by=r["from_name"])
        store.run("UPDATE offers SET status = 'accepted', task_id = ?, decided_at = ? WHERE id = ?",
                  task_id, iso(), offer_id)
    if r["from_user_id"]:
        notify.send(store, r["from_user_id"], f"Accepted: {r['title']}", f"It's on {user['name']}'s list now.",
                    "/#offers")
    return {"offer": to_dict(_row(store, offer_id)), "task": tasks.get(store, task_id)}


def decline(store: Store, user: dict, offer_id: int, note: str = "") -> dict:
    with store.tx():
        r = _answerable(store, user, offer_id, "declines")
        store.run("UPDATE offers SET status = 'declined', decline_note = ?, decided_at = ? WHERE id = ?",
                  note[:500], iso(), offer_id)
    if r["from_user_id"]:
        notify.send(store, r["from_user_id"], f"Declined: {r['title']}", note, "/#offers")
    return to_dict(_row(store, offer_id))


def withdraw(store: Store, user: dict, offer_id: int) -> dict:
    with store.tx():
        r = _visible(store, user, offer_id)
        if r["from_user_id"] != user["id"]:
            raise TaskError("You can only withdraw your own offers.", 403)
        if r["status"] != "pending":
            raise TaskError(f"This offer was already {r['status']}.", 409)
        store.run("UPDATE offers SET status = 'withdrawn', decided_at = ? WHERE id = ?", iso(), offer_id)
    return to_dict(_row(store, offer_id))
