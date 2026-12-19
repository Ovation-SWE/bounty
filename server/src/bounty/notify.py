"""Notifications to a member.

Every notification is stored for its member (the Android app polls GET /api/notifications), then pushed to:
  - ntfy: the server's 'ntfyServer' (default https://ntfy.sh) + the member's own 'ntfyTopic'
  - web push: every browser subscription of that member (VAPID keys made on first use)
Delivery runs on a background thread and never fails the request that caused it.

`extra` (reminders) rides along in the web push payload ({task, reminder, actions}: the service worker shows
Complete / Snooze buttons that call the API with the browser's session). ntfy gets a `view` action that opens the
task: an `http` action would have to carry a credential in a payload that a public ntfy topic exposes.
"""

import base64
import json
import logging
import threading

import httpx

from .db import Store, iso

log = logging.getLogger("bounty.notify")

BACKGROUND = True  # tests set this to False to deliver inline
transport: httpx.BaseTransport | None = None  # tests swap in a mock transport for ntfy


def send(store: Store, user_id: int | None, title: str, body: str = "", url: str = "",
         extra: dict | None = None) -> int | None:
    """Notify one member. With no one to tell (None), or a closed account (accounts.py), nothing happens."""
    if user_id is None or store.one("SELECT 1 FROM users WHERE id = ? AND disabled IS NOT NULL", user_id):
        return None
    cur = store.run("INSERT INTO notifications (user_id, title, body, url, at, extra) VALUES (?, ?, ?, ?, ?, ?)",
                    user_id, title, body, url, iso(), json.dumps(extra) if extra else None)
    if BACKGROUND:
        threading.Thread(target=_deliver, args=(store, user_id, title, body, url, extra), daemon=True).start()
    else:
        _deliver(store, user_id, title, body, url, extra)
    return cur.lastrowid


def since(store: Store, user_id: int, after: int = 0, limit: int = 50) -> list[dict]:
    """Newest first. A reminder's also carries `task`, `reminder` and `actions` (the Android buttons)."""
    out = []
    for r in store.all("SELECT id, title, body, url, at, extra FROM notifications"
                       " WHERE user_id = ? AND id > ? ORDER BY id DESC LIMIT ?", user_id, after, limit):
        n = dict(r)
        extra = json.loads(n.pop("extra") or "{}")
        out.append({**n, **{k: extra[k] for k in ("task", "reminder", "actions") if k in extra}})
    return out


def _deliver(store: Store, user_id: int, title: str, body: str, url: str, extra: dict | None = None) -> None:
    try:
        _ntfy(store, user_id, title, body, url, extra)
    except Exception as e:  # noqa: BLE001 - delivery is best effort
        log.warning("ntfy delivery failed: %s", e)
    try:
        _webpush(store, user_id, title, body, url, extra)
    except Exception as e:  # noqa: BLE001
        log.warning("web push delivery failed: %s", e)


def _ntfy(store: Store, user_id: int, title: str, body: str, url: str, extra: dict | None = None) -> None:
    topic = store.user_setting(user_id, "ntfyTopic")
    if not topic:
        return
    server = (store.setting("ntfyServer") or "https://ntfy.sh").rstrip("/")
    base = (store.setting("publicUrl") or "").rstrip("/")
    headers = {"Title": title.encode("utf-8").decode("latin-1", "ignore"), "Tags": "moneybag"}
    if base and url:
        headers["Click"] = base + url
        if extra and extra.get("task"):
            headers["Actions"] = f"view, Open task, {base + url}, clear=true"
    token = store.setting("ntfyToken")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    with httpx.Client(timeout=10, transport=transport) as c:
        c.post(f"{server}/{topic}", content=(body or title).encode(), headers=headers).raise_for_status()


# --- web push -------------------------------------------------------------------------------------

def vapid_public_key(store: Store) -> str:
    """The applicationServerKey browsers subscribe with (base64url, uncompressed P-256 point)."""
    from cryptography.hazmat.primitives import serialization

    v = _vapid(store)
    raw = v.public_key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _vapid(store: Store):
    from py_vapid import Vapid02

    pem = store.setting("vapidPrivatePem")
    if not pem:
        v = Vapid02()
        v.generate_keys()
        pem = v.private_pem().decode()
        store.set_setting("vapidPrivatePem", pem)
    return Vapid02.from_pem(pem.encode())


def subscribe(store: Store, user_id: int, sub: dict) -> None:
    endpoint = sub.get("endpoint")
    if not endpoint or not isinstance(sub.get("keys"), dict):
        raise ValueError("A push subscription needs an endpoint and keys.")
    store.run("INSERT INTO push_subs (endpoint, user_id, sub, created) VALUES (?, ?, ?, ?) "
              "ON CONFLICT(endpoint) DO UPDATE SET user_id = excluded.user_id, sub = excluded.sub",
              endpoint, user_id, json.dumps(sub), iso())


def unsubscribe(store: Store, endpoint: str, user_id: int | None = None) -> None:
    """Forget a subscription: a member's own (user_id), or any that the push service says is gone."""
    if user_id is None:
        store.run("DELETE FROM push_subs WHERE endpoint = ?", endpoint)
    else:
        store.run("DELETE FROM push_subs WHERE endpoint = ? AND user_id = ?", endpoint, user_id)


def _webpush(store: Store, user_id: int, title: str, body: str, url: str, extra: dict | None = None) -> None:
    rows = store.all("SELECT endpoint, sub FROM push_subs WHERE user_id = ?", user_id)
    if not rows:
        return
    from pywebpush import WebPushException, webpush

    vapid = _vapid(store)
    claims_sub = store.setting("vapidSubject") or "mailto:bounty@localhost"
    data = json.dumps({**(extra or {}), "title": title, "body": body, "url": url or "/"})
    for r in rows:
        try:
            webpush(json.loads(r["sub"]), data, vapid_private_key=vapid, vapid_claims={"sub": claims_sub},
                    timeout=10, ttl=86400)
        except WebPushException as e:
            if e.response is not None and e.response.status_code in (404, 410):
                unsubscribe(store, r["endpoint"])
            else:
                log.warning("web push to %s failed: %s", r["endpoint"][:40], e)
