"""Paired apps: the pairing handshake, app tokens and spending.

Pairing:
  1. the app calls POST /api/v1/pair {name} and shows the 6-digit code it gets back
  2. a member approves that code in Bounty (web, CLI); the app then belongs to them and spends their points
  3. the app polls POST /api/v1/pair/{id}/claim and receives its token, once
A pairing request expires after PAIR_TTL seconds.
"""

import secrets
from datetime import timedelta

from . import ledger
from .auth import APP_PREFIX, new_token, token_hash
from .db import Store, iso, now, parse_time

PAIR_TTL = 600
MAX_BATCH = 500


class AppError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def start_pair(store: Store, name: str) -> dict:
    name = name.strip()[:80]
    if not name:
        raise AppError("An app needs a name to pair.")
    pair_id = secrets.token_urlsafe(16)
    code = f"{secrets.randbelow(10**6):06d}"
    store.run("INSERT INTO pairs (id, name, code, created) VALUES (?, ?, ?, ?)", pair_id, name, code, iso())
    return {"pairId": pair_id, "code": code, "expiresIn": PAIR_TTL}


def _live(row) -> bool:
    return now() - parse_time(row["created"]) < timedelta(seconds=PAIR_TTL)


def pending_pairs(store: Store) -> list[dict]:
    return [{"pairId": r["id"], "name": r["name"], "code": r["code"], "created": r["created"]}
            for r in store.all("SELECT * FROM pairs WHERE status = 'pending' ORDER BY created DESC")
            if _live(r)]


def approve(store: Store, user: dict, code: str, approve: bool = True) -> dict:
    code = code.strip().replace(" ", "")
    rows = [r for r in store.all("SELECT * FROM pairs WHERE code = ? AND status = 'pending'", code) if _live(r)]
    if not rows:
        raise AppError("No app is waiting with that code. Codes expire after 10 minutes.", 404)
    row = rows[0]
    with store.tx():
        if not approve:
            store.run("UPDATE pairs SET status = 'denied', user_id = ? WHERE id = ?", user["id"], row["id"])
            return {"name": row["name"], "status": "denied"}
        cur = store.run("INSERT INTO apps (user_id, name, created) VALUES (?, ?, ?)", user["id"], row["name"], iso())
        store.run("UPDATE pairs SET status = 'approved', app_id = ?, user_id = ? WHERE id = ?", cur.lastrowid, user["id"],
                  row["id"])
    return {"name": row["name"], "status": "approved", "appId": cur.lastrowid}


def claim(store: Store, pair_id: str) -> dict:
    """Pending -> {'status': 'pending'}; approved -> the token, exactly once."""
    row = store.one("SELECT * FROM pairs WHERE id = ?", pair_id)
    if not row:
        raise AppError("Unknown pairing request.", 404)
    if row["status"] == "pending":
        if not _live(row):
            raise AppError("This pairing request expired. Start again.", 410)
        return {"status": "pending"}
    if row["status"] == "denied":
        raise AppError("Pairing was declined in Bounty.", 403)
    if row["status"] == "claimed":
        raise AppError("This pairing was already used.", 410)
    token = new_token(APP_PREFIX)
    with store.tx():
        store.run("UPDATE apps SET token_hash = ? WHERE id = ?", token_hash(token), row["app_id"])
        store.run("UPDATE pairs SET status = 'claimed' WHERE id = ?", pair_id)
    return {"status": "approved", "token": token, "appId": row["app_id"], "name": row["name"]}


def app_for(store: Store, token: str | None) -> dict | None:
    """The app a token belongs to: {id, name, userId}. It reaches only that member's wallet."""
    if not token or not token.startswith(APP_PREFIX):
        return None
    row = store.one("SELECT a.* FROM apps a LEFT JOIN users u ON u.id = a.user_id WHERE a.token_hash = ? AND a.revoked = 0"
                    " AND u.disabled IS NULL", token_hash(token))  # a closed account's apps stop (accounts.py)
    if not row:
        return None
    store.run("UPDATE apps SET last_seen = ? WHERE id = ?", iso(), row["id"])
    return {"id": row["id"], "name": row["name"], "userId": row["user_id"]}


def list_apps(store: Store, user_id: int) -> list[dict]:
    out = []
    for r in store.all("SELECT * FROM apps WHERE user_id = ? AND token_hash IS NOT NULL ORDER BY created", user_id):
        spent = store.one("SELECT COALESCE(-SUM(points), 0) AS s FROM entries WHERE app_id = ? AND kind = 'spend'",
                          r["id"])["s"]
        out.append({"id": r["id"], "name": r["name"], "created": r["created"], "lastSeen": r["last_seen"],
                    "revoked": bool(r["revoked"]), "spent": spent / 100})
    return out


def revoke(store: Store, user: dict, app_id: int) -> None:
    if not store.run("UPDATE apps SET revoked = 1 WHERE id = ? AND user_id = ?", app_id, user["id"]).rowcount:
        raise AppError("No such app.", 404)


def spend(store: Store, app: dict, spends: list[dict]) -> dict:
    """Record a batch of spends. Each needs points > 0 and an idem_key unique within the app.
    Already-recorded keys are skipped, so a batch can be retried whole."""
    if len(spends) > MAX_BATCH:
        raise AppError(f"Send at most {MAX_BATCH} spends at a time.")
    recorded = 0
    with store.tx():
        for s in spends:
            pts = s.get("points")
            if not isinstance(pts, (int, float)) or pts <= 0 or pts > 100000:
                raise AppError("Each spend needs points greater than 0.")
            key = str(s.get("idem_key") or s.get("idemKey") or "")
            if not key:
                raise AppError("Each spend needs an idem_key so retries count once.")
            at = s.get("at")
            if at:
                try:
                    at = iso(parse_time(at))
                except ValueError:
                    raise AppError(f"Bad time {at!r}; use ISO 8601.") from None
            if ledger.record(store, app["userId"], "spend", pts, app_id=app["id"], item=str(s.get("item") or ""),
                             device=str(s.get("device") or ""), idem_key=f"app{app['id']}:{key}", at=at):
                recorded += 1
    from . import allowance
    return {**allowance.app_wallet(store, app["userId"]), "recorded": recorded}
