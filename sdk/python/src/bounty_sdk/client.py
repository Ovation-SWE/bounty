"""The Bounty client: wallet, spends with an offline queue, pairing."""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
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


@dataclass
class Allowance:
    """Today's app time (one pool across all apps). `gate` decides; `paid` means points buy this time."""
    enabled: bool
    day: str
    budget_min: int
    used_min: int
    remaining_min: int
    band: str  # open | tight | floor
    message: str  # generic; never names the member's tasks
    valid_until: str  # cache until then
    gate: dict  # {allow, reason, paid}
    price_factor: float | None = None  # multiply your own price by it, when points may buy more time
    bundles: list = field(default_factory=list)  # free windows: [{item, session, until}]
    queued_min: int = 0  # reported but not yet sent
    offline: bool = False
    expired: bool = False  # past valid_until: no minutes are assumed until Bounty answers again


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

    # --- the allowance ------------------------------------------------------------------------------

    def _allowance_from(self, s: dict, offline: bool, now: float | None = None) -> Allowance | None:
        a = s.get("allowance")
        if not a:
            return None
        queued_min = int(sum(u["seconds"] for u in s.get("usage", []) if not u.get("session")) // 60)
        t = time.time() if now is None else now
        expired = bool(a.get("validUntil")) and t >= datetime.fromisoformat(a["validUntil"].replace("Z", "+00:00")).timestamp()
        remaining = 0 if expired else max(0, a["remainingMin"] - queued_min)
        gate = a.get("gate")
        if offline or queued_min or expired or not gate:
            w = self._wallet_from(s, offline=False)
            points = bool(w and w.available > 0)
            if not a.get("enabled"):
                gate = {"allow": points, "reason": "points" if points else "noPoints", "paid": True}
            elif (a.get("gate") or {}).get("reason") == "debt" and not points:
                gate = {"allow": False, "reason": "debt", "paid": False}
            elif remaining > 0:
                gate = {"allow": True, "reason": "allowance", "paid": False}
            elif a.get("priceFactor") is not None and points:
                gate = {"allow": True, "reason": "points", "paid": True}
            else:
                gate = {"allow": False, "reason": "allowanceUsed", "paid": False}
        return Allowance(enabled=bool(a.get("enabled")), day=a.get("day", ""), budget_min=a.get("budgetMin", 0),
                         used_min=a.get("usedMin", 0) + queued_min, remaining_min=remaining, band=a.get("band", "open"),
                         message=a.get("message", ""), valid_until=a.get("validUntil", ""), gate=gate,
                         price_factor=a.get("priceFactor"), bundles=a.get("bundles", []), queued_min=queued_min,
                         offline=offline, expired=expired)

    def _remember_allowance(self, s: dict, a: dict) -> None:
        s["allowance"] = {k: v for k, v in a.items() if k != "recorded"}

    def cached_allowance(self) -> Allowance | None:
        """The last known allowance minus queued usage, without a network call (None if never fetched)."""
        return self._allowance_from(self._state(), offline=False)

    def allowance(self) -> Allowance | None:
        """Today's allowance from Bounty, sending queued usage first. Offline: the cached one (offline=True) or None."""
        with self._lock:
            try:
                if self._state().get("usage"):
                    self.flush_usage()
                a = self._req("GET", f"{self.prefix}/allowance")
            except httpx.HTTPError:
                return self._allowance_from(self._state(), offline=True)
            s = self._state()
            self._remember_allowance(s, a)
            self.store.save(s)
            return self._allowance_from(s, offline=False)

    def gate(self, refresh: bool = True) -> dict:
        """Allowance first: {allow, reason, paid}. Without an allowance (never fetched), the wallet decides."""
        a = self.allowance() if refresh else self.cached_allowance()
        if a:
            return a.gate
        w = self.wallet() if refresh else self.cached()
        ok = bool(w and w.can_spend)
        return {"allow": ok, "reason": "points" if ok else "noPoints", "paid": True}

    def report_usage(self, seconds: float, item: str = "", *, key: str | None = None, at: str | None = None,
                     session: str | None = None, send: bool = True) -> Allowance | None:
        """Report seconds of real use. Never lost: offline, it waits for the next flush_usage()."""
        seconds = int(round(seconds))
        if seconds < 1:
            return self.cached_allowance()
        with self._lock:
            s = self._state()
            u = {"item": item[:200], "seconds": min(seconds, 86400), "idem_key": key or uuid.uuid4().hex, "at": at or _now()}
            if session:
                u["session"] = str(session)[:100]
            s.setdefault("usage", []).append(u)
            self.store.save(s)
        return self.flush_usage() if send else self.cached_allowance()

    def flush_usage(self) -> Allowance | None:
        """Send queued usage. Returns the fresh allowance, or the cached one (offline=True)."""
        with self._lock:
            while True:
                s = self._state()
                batch = s.get("usage", [])[:500]
                if not batch:
                    return self._allowance_from(s, offline=False)
                try:
                    a = self._req("POST", f"{self.prefix}/usage", json={"usage": batch})
                except httpx.HTTPError:
                    return self._allowance_from(s, offline=True)
                s = self._state()
                sent = {u["idem_key"] for u in batch}
                s["usage"] = [u for u in s.get("usage", []) if u["idem_key"] not in sent]
                self._remember_allowance(s, a)
                self.store.save(s)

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
