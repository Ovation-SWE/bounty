"""Offers: other people propose tasks, the owner accepts or declines.

    pending --(owner accepts)--> accepted   (a normal open task now exists)
            --(owner declines)-> declined
            --(sender withdraws, partner only)-> withdrawn

Who can offer:
    the accountability partner   from their account; may attach a penalty (the only one who can)
    anyone else                  through an invite link the owner made (a bty_inv_ token, no account);
                                 never a penalty
An offer costs the owner nothing until accepted. Accepting is the owner's only gate, so a guest's
points are a suggestion: the owner can change the points or due time when accepting.
"""

import hashlib
import json
import secrets

from . import notify, tasks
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
        "decidedAt": r["decided_at"],
    }


def _row(store: Store, offer_id: int):
    r = store.one("SELECT * FROM offers WHERE id = ?", offer_id)
    if not r:
        raise TaskError(f"No offer #{offer_id}.", 404)
    return r


# --- invites (owner) -------------------------------------------------------------------------------

def invite_dict(r) -> dict:
    return {"id": r["id"], "label": r["label"], "created": r["created"], "revoked": bool(r["revoked"])}


def create_invite(store: Store, label: str) -> dict:
    label = label.strip()[:60]
    if not label:
        raise TaskError("Name the link, e.g. who it's for.")
    token = INVITE_PREFIX + secrets.token_urlsafe(24)
    cur = store.run("INSERT INTO invites (label, token_hash, created) VALUES (?, ?, ?)", label, _hash(token), iso())
    return {**invite_dict(store.one("SELECT * FROM invites WHERE id = ?", cur.lastrowid)),
            "token": token, "path": f"/offer.html#{token}"}


def list_invites(store: Store) -> list[dict]:
    return [invite_dict(r) for r in store.all("SELECT * FROM invites ORDER BY id DESC")]


def revoke_invite(store: Store, invite_id: int) -> None:
    if not store.run("UPDATE invites SET revoked = 1 WHERE id = ?", invite_id).rowcount:
        raise TaskError("No such invite link.", 404)


def invite_for(store: Store, token: str):
    if not token.startswith(INVITE_PREFIX):
        return None
    return store.one("SELECT * FROM invites WHERE token_hash = ? AND revoked = 0", _hash(token))


# --- sending ---------------------------------------------------------------------------------------

def _create(store: Store, data: dict, *, from_name: str, user_id: int | None, invite_id: int | None,
            idem_key: str | None) -> dict:
    data = {k: v for k, v in data.items() if k not in ("name", "idem_key")}
    unknown = set(data) - set(FIELDS)
    if unknown:
        raise TaskError(f"Can't offer {', '.join(sorted(unknown))}. An offer has {', '.join(FIELDS)}.")
    if user_id is None and data.get("penalty") not in (None, 0):
        raise TaskError("Only the accountability partner can attach a penalty.", 403)
    d = tasks._clean(data, partial=False)
    penalty = d.get("penalty") or 0
    with store.tx():
        if idem_key:
            seen = store.one("SELECT * FROM offers WHERE idem_key = ?", idem_key[:100])
            if seen:
                return to_dict(seen)
        if invite_id is not None:
            n = store.one("SELECT COUNT(*) AS n FROM offers WHERE invite_id = ? AND status = 'pending'", invite_id)["n"]
            if n >= MAX_PENDING_PER_INVITE:
                raise TaskError("Too many offers are waiting on this link. Try again once some are answered.", 429)
        cur = store.run(
            "INSERT INTO offers (from_name, from_user_id, invite_id, title, notes, points, penalty, project, tags,"
            " due, idem_key, created) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            from_name, user_id, invite_id, d["title"], d.get("notes", ""), d["points"], penalty,
            d.get("project", ""), d.get("tags", "[]"), d.get("due"), idem_key[:100] if idem_key else None, iso())
    offer = to_dict(_row(store, cur.lastrowid))
    pts = f"{offer['points']:g} points" + (f", -{offer['penalty']:g} if missed" if penalty else "")
    notify.send(store, "owner", f"Offer from {from_name}: {offer['title']}", pts, "/#offers")
    return offer


def from_partner(store: Store, user: dict, data: dict) -> dict:
    if user["role"] != "partner":
        raise TaskError("Only your partner or an invite link can offer you tasks. Add your own with a task.", 403)
    return _create(store, data, from_name=user["name"], user_id=user["id"], invite_id=None,
                   idem_key=data.get("idem_key"))


def from_guest(store: Store, invite, data: dict) -> dict:
    name = str(data.get("name") or "").strip()[:60]
    if not name:
        raise TaskError("Say who you are, so they know who the offer is from.")
    return _create(store, data, from_name=name, user_id=None, invite_id=invite["id"], idem_key=data.get("idem_key"))


# --- answering -------------------------------------------------------------------------------------

def list_offers(store: Store, user: dict, status: str | None = None) -> list[dict]:
    sql, args = "SELECT * FROM offers WHERE 1=1", []
    if user["role"] == "partner":  # a partner sees what they sent, not the guests'
        sql += " AND from_user_id = ?"
        args.append(user["id"])
    if status:
        sql += " AND status = ?"
        args.append(status)
    sql += " ORDER BY CASE status WHEN 'pending' THEN 0 ELSE 1 END, id DESC LIMIT 200"
    return [to_dict(r) for r in store.all(sql, *args)]


def accept(store: Store, user: dict, offer_id: int, changes: dict | None = None) -> dict:
    if user["role"] != "owner":
        raise TaskError("Only the owner accepts offers.", 403)
    changes = changes or {}
    if set(changes) - {"points", "due"}:
        raise TaskError("When accepting you can only change the points or the due time.")
    with store.tx():
        r = _row(store, offer_id)
        if r["status"] != "pending":
            raise TaskError(f"This offer was already {r['status']}.", 409)
        d = {"title": r["title"], "notes": r["notes"], "points": points(r["points"]), "project": r["project"],
             "tags": json.loads(r["tags"]), "due": r["due"], **changes}
        d = tasks._clean(d, partial=False)
        task_id = tasks.insert(store, d, r["penalty"], r["from_user_id"], offered_by=r["from_name"])
        store.run("UPDATE offers SET status = 'accepted', task_id = ?, decided_at = ? WHERE id = ?",
                  task_id, iso(), offer_id)
    if r["from_user_id"]:
        notify.send(store, "partner", f"Accepted: {r['title']}", "It's on their list now.", "/#offers")
    return {"offer": to_dict(_row(store, offer_id)), "task": tasks.get(store, task_id)}


def decline(store: Store, user: dict, offer_id: int, note: str = "") -> dict:
    if user["role"] != "owner":
        raise TaskError("Only the owner declines offers.", 403)
    with store.tx():
        r = _row(store, offer_id)
        if r["status"] != "pending":
            raise TaskError(f"This offer was already {r['status']}.", 409)
        store.run("UPDATE offers SET status = 'declined', decline_note = ?, decided_at = ? WHERE id = ?",
                  note[:500], iso(), offer_id)
    if r["from_user_id"]:
        notify.send(store, "partner", f"Declined: {r['title']}", note, "/#offers")
    return to_dict(_row(store, offer_id))


def withdraw(store: Store, user: dict, offer_id: int) -> dict:
    with store.tx():
        r = _row(store, offer_id)
        if user["role"] != "partner" or r["from_user_id"] != user["id"]:
            raise TaskError("You can only withdraw your own offers.", 403)
        if r["status"] != "pending":
            raise TaskError(f"This offer was already {r['status']}.", 409)
        store.run("UPDATE offers SET status = 'withdrawn', decided_at = ? WHERE id = ?", iso(), offer_id)
    return to_dict(_row(store, offer_id))
