"""The Bounty client: wallet, spends with an offline queue, pairing."""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

import httpx

from .stores import MemoryStore, Store


class BountyError(Exception):
    """Bounty answered with an error. The message is a sentence you can show the user."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class NotPaired(BountyError):
    """The token is missing, unknown or revoked: pair again."""


@dataclass
class Wallet:
    balance: float
    can_spend: bool
    pending: float = 0.0
    as_of: str = ""
    offline: bool = False  # True when this is the cached wallet because Bounty couldn't be reached
    queued: float = 0.0    # spends not yet sent

    @property
    def available(self) -> float:
        """What can still be spent: the balance minus queued spends."""
        return round(self.balance - self.queued, 2)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Bounty:
    def __init__(self, url: str, token: str | None = None, *, store: Store | None = None, device: str = "",
                 timeout: float = 10, transport: httpx.BaseTransport | None = None, prefix: str = "/api/v1",
                 auth: bool = True):
        self.url = url.rstrip("/")
        self.prefix = prefix.rstrip("/")
        self.use_auth = auth  # False: a proxy on the app's own server adds the token
        self.token = token
        self.device = device[:100]
        self.store = store or MemoryStore()
        self._lock = threading.RLock()
        self._http = httpx.Client(base_url=self.url, timeout=timeout, transport=transport)

    # --- HTTP ---------------------------------------------------------------------------------------

    def _req(self, method: str, path: str, auth: bool = True, **kw) -> dict:
        headers = kw.pop("headers", {})
        if auth and self.use_auth:
            if not self.token:
                raise NotPaired("This app isn't paired with Bounty yet.")
            headers["Authorization"] = f"Bearer {self.token}"
        r = self._http.request(method, path, headers=headers, **kw)  # httpx.HTTPError = offline
        if 502 <= r.status_code <= 504:  # a proxy in front of Bounty couldn't reach it
            raise httpx.ConnectError(f"Bounty unreachable ({r.status_code})", request=r.request)
        if r.status_code >= 400:
            try:
                detail = r.json().get("detail", r.text)
            except ValueError:
                detail = r.text
            raise (NotPaired if r.status_code == 401 else BountyError)(str(detail), r.status_code)
        return r.json()

    # --- state --------------------------------------------------------------------------------------

    def _state(self) -> dict:
        s = self.store.load()
        s.setdefault("queue", [])
        return s

    def _queued(self, s: dict) -> float:
        return round(sum(q["points"] for q in s["queue"]), 2)

    def _wallet_from(self, s: dict, offline: bool) -> Wallet | None:
        w = s.get("wallet")
        if not w:
            return None
        q = self._queued(s)
        return Wallet(balance=w["balance"], can_spend=w["balance"] - q > 0, pending=w.get("pending", 0),
                      as_of=w.get("asOf", ""), offline=offline, queued=q)

    def _remember(self, s: dict, w: dict) -> None:
        s["wallet"] = {k: w[k] for k in ("balance", "canSpend", "pending", "asOf") if k in w}

    # --- public API ---------------------------------------------------------------------------------

    @property
    def paired(self) -> bool:
        return not self.use_auth or bool(self.token)

    def hello(self) -> dict:
        return self._req("GET", f"{self.prefix}/hello", auth=False)

    def wallet(self) -> Wallet | None:
        """The balance from Bounty, sending queued spends first. Offline: the cached wallet (offline=True),
        or None if there's never been one."""
        with self._lock:
            try:
                if self._state()["queue"]:
                    self.flush()
                w = self._req("GET", f"{self.prefix}/wallet")
            except httpx.HTTPError:
                return self._wallet_from(self._state(), offline=True)
            s = self._state()
            self._remember(s, w)
            self.store.save(s)
            return self._wallet_from(s, offline=False)

    def cached(self) -> Wallet | None:
        """The last known wallet, minus queued spends, without a network call."""
        return self._wallet_from(self._state(), offline=False)

    def can_spend(self, refresh: bool = True) -> bool:
        """Hard gate: may paid usage start or continue? Offline, the cached balance decides; with no
        cache at all, no."""
        w = self.wallet() if refresh else self.cached()
        return bool(w and w.can_spend)

    def spend(self, points: float, item: str = "", *, key: str | None = None, at: str | None = None,
              send: bool = True) -> Wallet | None:
        """Queue a spend and (unless send=False) try to send the queue. Never loses a spend: if Bounty
        can't be reached it stays queued for the next flush()."""
        points = round(points, 2)
        if points <= 0:
            return self.cached()
        with self._lock:
            s = self._state()
            s["queue"].append({"points": points, "item": item[:200], "idem_key": key or uuid.uuid4().hex,
                               "at": at or _now(), "device": self.device})
            self.store.save(s)
        return self.flush() if send else self.cached()

    def flush(self) -> Wallet | None:
        """Send queued spends. Returns the fresh wallet, or the cached one (offline=True) if Bounty
        can't be reached."""
        with self._lock:
            s = self._state()
            batch = s["queue"][:500]
            if not batch:
                return self.cached()
            try:
                w = self._req("POST", f"{self.prefix}/spend", json={"spends": batch})
            except httpx.HTTPError:
                return self._wallet_from(s, offline=True)
            s = self._state()
            sent = {q["idem_key"] for q in batch}
            s["queue"] = [q for q in s["queue"] if q["idem_key"] not in sent]
            self._remember(s, w)
            self.store.save(s)
        if s["queue"]:
            return self.flush()
        return self._wallet_from(s, offline=False)

    def pair(self, app_name: str) -> Pairing:
        r = self._req("POST", f"{self.prefix}/pair", auth=False, json={"name": app_name})
        return Pairing(self, r["pairId"], r["code"], r.get("expiresIn", 600))


class Pairing:
    """Show `code` to the user; `wait()` returns the token once they approve it in Bounty."""

    def __init__(self, bounty: Bounty, pair_id: str, code: str, expires_in: int):
        self.bounty, self.pair_id, self.code, self.expires_in = bounty, pair_id, code, expires_in

    def poll(self) -> str | None:
        r = self.bounty._req("POST", f"{self.bounty.prefix}/pair/{self.pair_id}/claim", auth=False)
        if r.get("status") == "approved":
            self.bounty.token = r["token"]
            return r["token"]
        return None

    def wait(self, timeout: float | None = None, every: float = 2.0) -> str:
        end = time.monotonic() + (timeout if timeout is not None else self.expires_in)
        while True:
            token = self.poll()
            if token:
                return token
            if time.monotonic() >= end:
                raise BountyError("Pairing wasn't approved in time.")
            time.sleep(every)
