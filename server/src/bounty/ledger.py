"""The ledger: an append-only list of point movements. Each member has their own wallet: their balance is
the sum of their own entries.

Every entry may carry an idempotency key. Writing the same key twice records it once, which makes
retried and offline-queued spends safe. Spends are accepted even when they take the balance below
zero: an app that was offline already let you use the time, so the debt is real.
"""

import sqlite3

from .db import Store, cents, iso, points

KINDS = ("earn", "revoke", "penalty", "spend", "adjust")
SIGN = {"earn": 1, "revoke": -1, "penalty": -1, "spend": -1, "adjust": 1}


def record(store: Store, user_id: int, kind: str, amount: float | int, *, task_id=None, app_id=None, item="",
           note="", device="", idem_key=None, at=None, raw=False) -> bool:
    """Write one entry. `amount` is in points (or cents with raw=True), always positive except for
    'adjust'. Returns False when `idem_key` was already recorded."""
    if kind not in KINDS:
        raise ValueError(f"unknown entry kind {kind!r}")
    c = int(amount) if raw else cents(amount)
    if kind != "adjust" and c < 0:
        raise ValueError("amount must be positive")
    try:
        store.run(
            "INSERT INTO entries (user_id, kind, points, task_id, app_id, item, note, device, idem_key, at, recorded)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            user_id, kind, SIGN[kind] * c, task_id, app_id, item[:200], note[:500], device[:100], idem_key,
            at or iso(), iso())
    except sqlite3.IntegrityError:
        if idem_key and store.one("SELECT 1 FROM entries WHERE idem_key = ?", idem_key):
            return False
        raise
    return True


def balance_cents(store: Store, user_id: int) -> int:
    return store.one("SELECT COALESCE(SUM(points), 0) AS b FROM entries WHERE user_id = ?", user_id)["b"]


def balance(store: Store, user_id: int) -> float:
    return points(balance_cents(store, user_id))


def pending(store: Store, user_id: int) -> float:
    """Points paid for tasks awaiting review. Always 0 now that partners replaced reviewers (`done` rows were made
    `approved`); kept in the wallet because /api/v1 stays additive."""
    return points(store.one("SELECT COALESCE(SUM(points), 0) AS p FROM tasks WHERE user_id = ? AND status = 'done'",
                            user_id)["p"])


def wallet(store: Store, user_id: int) -> dict:
    b = balance(store, user_id)
    return {"balance": b, "canSpend": b > 0, "pending": pending(store, user_id), "asOf": iso()}


def history(store: Store, user_id: int, limit: int = 100, before: int | None = None,
            app_id: int | None = None) -> list[dict]:
    q = ("SELECT e.*, t.title AS task_title, a.name AS app_name FROM entries e"
         " LEFT JOIN tasks t ON t.id = e.task_id LEFT JOIN apps a ON a.id = e.app_id WHERE e.user_id = ?")
    args: list = [user_id]
    if before:
        q += " AND e.id < ?"
        args.append(before)
    if app_id:
        q += " AND e.app_id = ?"
        args.append(app_id)
    q += " ORDER BY e.id DESC LIMIT ?"
    args.append(max(1, min(limit, 1000)))
    return [{
        "id": r["id"], "kind": r["kind"], "points": points(r["points"]), "at": r["at"],
        "item": r["item"], "note": r["note"], "device": r["device"],
        "task": {"id": r["task_id"], "title": r["task_title"]} if r["task_id"] else None,
        "app": {"id": r["app_id"], "name": r["app_name"]} if r["app_id"] else None,
    } for r in store.all(q, *args)]
