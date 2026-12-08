"""Notifications to the owner or the partner.

Every notification is stored (the Android app polls GET /api/notifications), then pushed to:
  - ntfy: settings 'ntfyServer' (default https://ntfy.sh) + 'ntfyOwnerTopic' / 'ntfyPartnerTopic'
  - web push: every browser subscription of a user with that role (VAPID keys made on first use)
Delivery runs on a background thread and never fails the request that caused it.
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


def send(store: Store, role: str, title: str, body: str = "", url: str = "") -> int:
    cur = store.run("INSERT INTO notifications (role, title, body, url, at) VALUES (?, ?, ?, ?, ?)",
                    role, title, body, url, iso())
    if BACKGROUND:
        threading.Thread(target=_deliver, args=(store, role, title, body, url), daemon=True).start()
    else:
        _deliver(store, role, title, body, url)
    return cur.lastrowid


def since(store: Store, role: str, after: int = 0, limit: int = 50) -> list[dict]:
    return [dict(r) for r in store.all(
        "SELECT id, title, body, url, at FROM notifications WHERE role = ? AND id > ? ORDER BY id DESC LIMIT ?",
        role, after, limit)]


def _deliver(store: Store, role: str, title: str, body: str, url: str) -> None:
    try:
        _ntfy(store, role, title, body, url)
    except Exception as e:  # noqa: BLE001 - delivery is best effort
        log.warning("ntfy delivery failed: %s", e)
    try:
        _webpush(store, role, title, body, url)
    except Exception as e:  # noqa: BLE001
        log.warning("web push delivery failed: %s", e)


def _ntfy(store: Store, role: str, title: str, body: str, url: str) -> None:
    topic = store.setting("ntfyOwnerTopic" if role == "owner" else "ntfyPartnerTopic")
    if not topic:
        return
    server = (store.setting("ntfyServer") or "https://ntfy.sh").rstrip("/")
    base = (store.setting("publicUrl") or "").rstrip("/")
    headers = {"Title": title.encode("utf-8").decode("latin-1", "ignore"), "Tags": "moneybag"}
    if base and url:
        headers["Click"] = base + url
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


def unsubscribe(store: Store, endpoint: str) -> None:
    store.run("DELETE FROM push_subs WHERE endpoint = ?", endpoint)


def _webpush(store: Store, role: str, title: str, body: str, url: str) -> None:
    rows = store.all("SELECT p.endpoint, p.sub FROM push_subs p JOIN users u ON u.id = p.user_id WHERE u.role = ?",
                     role)
    if not rows:
        return
    from pywebpush import WebPushException, webpush

    vapid = _vapid(store)
    claims_sub = store.setting("vapidSubject") or "mailto:bounty@localhost"
    data = json.dumps({"title": title, "body": body, "url": url or "/"})
    for r in rows:
        try:
            webpush(json.loads(r["sub"]), data, vapid_private_key=vapid, vapid_claims={"sub": claims_sub},
                    timeout=10, ttl=86400)
        except WebPushException as e:
            if e.response is not None and e.response.status_code in (404, 410):
                unsubscribe(store, r["endpoint"])
            else:
                log.warning("web push to %s failed: %s", r["endpoint"][:40], e)
