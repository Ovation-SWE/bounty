// Generated from src/bounty.js by scripts/build-global.js. Do not edit.
(function (global) {
"use strict";
// @bounty/sdk: let a web or Node app spend the user's Bounty points.
// Zero dependencies, plain ES modules. Mirrors the Python SDK; the HTTP contract is sdk/openapi.yaml.
//
//   import { Bounty, Meter } from "./bounty.js";
//   const bounty = new Bounty({ url: "http://nas:8777", token, storage: localStorage, device: "phone" });
//   if (!(await bounty.canSpend())) showMessage("Out of Bounty points. Finish a task to earn more.");
//   const meter = new Meter(bounty, { minutesPerPoint: 3, item: "listening", onExhausted: pause });
//   meter.tick(5);        // 5 s of real use; or meter.start() / meter.update() / await meter.stop()
//
// Allowance first (when the member has turned the allowance on):
//   const g = await bounty.gate();          // {allow, reason, paid}
//   if (!g.allow) stop(); else if (g.paid) chargePoints(); // paid: points buy time past the allowance
//   await bounty.reportUsage(60, "listening");             // every minute of real use, always accepted

class BountyError extends Error {
  constructor(message, status) {
    super(message);
    this.name = "BountyError";
    this.status = status;
  }
}

/** The token is missing, unknown or revoked: pair again. */
class NotPaired extends BountyError {
  constructor(message, status) {
    super(message, status);
    this.name = "NotPaired";
  }
}

/** Thrown inside the SDK when Bounty can't be reached; callers see the offline/cached wallet instead. */
class Offline extends Error {}

/** A localStorage-compatible store that lives in memory. */
class MemoryStorage {
  constructor() { this.map = new Map(); }
  getItem(k) { return this.map.has(k) ? this.map.get(k) : null; }
  setItem(k, v) { this.map.set(k, String(v)); }
}

const round2 = (n) => Math.round(n * 100) / 100;
const nowIso = () => new Date().toISOString().replace(/\.\d+Z$/, "Z");
const uuid = () => globalThis.crypto?.randomUUID?.() ??
  `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}-${Math.random().toString(36).slice(2)}`;

class Bounty {
  /**
   * @param {{url: string, token?: string|null, storage?: {getItem(k:string):string|null, setItem(k:string,v:string):void},
   *          storageKey?: string, device?: string, fetch?: typeof fetch, timeout?: number}} opts
   */
  constructor({ url, token = null, storage, storageKey = "bounty", device = "", fetch: f, timeout = 10000,
    prefix = "/api/v1", auth = true } = {}) {
    if (!url) throw new Error("Bounty needs the server url");
    this.url = url.replace(/\/+$/, "");
    this.prefix = prefix.replace(/\/+$/, "");
    // auth: false = a proxy on the app's own server holds the token (it sees the page's own cookies)
    this.useAuth = auth;
    this.token = token;
    this.storage = storage ?? new MemoryStorage();
    this.storageKey = storageKey;
    this.device = String(device).slice(0, 100);
    this._fetch = f ?? globalThis.fetch.bind(globalThis);
    this.timeout = timeout;
    this._flushing = null;
    this._flushingUsage = null;
  }

  get paired() { return !this.useAuth || Boolean(this.token); }

  async _req(method, path, { auth = true, body } = {}) {
    const headers = { "Content-Type": "application/json" };
    if (auth && this.useAuth) {
      if (!this.token) throw new NotPaired("This app isn't paired with Bounty yet.");
      headers.Authorization = `Bearer ${this.token}`;
    }
    const ctl = typeof AbortController === "function" ? new AbortController() : null;
    const timer = ctl && setTimeout(() => ctl.abort(), this.timeout);
    let r;
    try {
      r = await this._fetch(this.url + path, {
        method, headers, body: body === undefined ? undefined : JSON.stringify(body), signal: ctl?.signal,
      });
    } catch (e) {
      throw new Offline(String(e?.message ?? e));
    } finally {
      if (timer) clearTimeout(timer);
    }
    // a proxy in front of Bounty (your app's own server) answers 502-504 when Bounty is unreachable
    if (r.status >= 502 && r.status <= 504) throw new Offline(`Bounty unreachable (${r.status})`);
    let data = null;
    try { data = await r.json(); } catch { /* not JSON */ }
    if (!r.ok) {
      const msg = (data && data.detail) || `Bounty answered ${r.status}`;
      throw new (r.status === 401 ? NotPaired : BountyError)(String(msg), r.status);
    }
    return data;
  }

  _state() {
    let s = {};
    try { s = JSON.parse(this.storage.getItem(this.storageKey) || "{}") || {}; } catch { s = {}; }
    if (!Array.isArray(s.queue)) s.queue = [];
    return s;
  }

  _save(s) { this.storage.setItem(this.storageKey, JSON.stringify(s)); }

  _wallet(s, offline) {
    if (!s.wallet) return null;
    const queued = round2(s.queue.reduce((a, q) => a + q.points, 0));
    const balance = s.wallet.balance;
    return {
      balance, queued, available: round2(balance - queued), canSpend: balance - queued > 0,
      pending: s.wallet.pending ?? 0, asOf: s.wallet.asOf ?? "", offline,
    };
  }

  _remember(s, w) {
    s.wallet = { balance: w.balance, canSpend: w.canSpend, pending: w.pending ?? 0, asOf: w.asOf ?? nowIso() };
  }

  hello() { return this._req("GET", `${this.prefix}/hello`, { auth: false }); }

  /** The last known wallet minus queued spends, with no network call. */
  cached() { return this._wallet(this._state(), false); }

  /** The wallet from Bounty, after sending queued spends. Offline: the cached one ({offline: true}) or null. */
  async wallet() {
    try {
      if (this._state().queue.length) await this.flush();
      const w = await this._req("GET", `${this.prefix}/wallet`);
      const s = this._state();
      this._remember(s, w);
      this._save(s);
      return this._wallet(s, false);
    } catch (e) {
      if (e instanceof Offline) return this._wallet(this._state(), true);
      throw e;
    }
  }

  /** Hard gate: may paid usage start or continue? Offline, the cached balance decides; no cache means no. */
  async canSpend({ refresh = true } = {}) {
    const w = refresh ? await this.wallet() : this.cached();
    return Boolean(w && w.canSpend);
  }

  /** Queue a spend and try to send it. A spend is never lost: offline, it waits for the next flush(). */
  async spend(points, item = "", { key, at, send = true } = {}) {
    points = round2(points);
    if (!(points > 0)) return this.cached();
    const s = this._state();
    s.queue.push({ points, item: String(item).slice(0, 200), idem_key: key ?? uuid(), at: at ?? nowIso(), device: this.device });
    this._save(s);
    return send ? this.flush() : this.cached();
  }

  /** Send queued spends. Returns the fresh wallet, or the cached one ({offline: true}). */
  flush() {
    if (!this._flushing) {
      this._flushing = this._flush().finally(() => { this._flushing = null; });
    }
    return this._flushing;
  }

  async _flush() {
    for (;;) {
      let s = this._state();
      const batch = s.queue.slice(0, 500);
      if (!batch.length) return this._wallet(s, false);
      let w;
      try {
        w = await this._req("POST", `${this.prefix}/spend`, { body: { spends: batch } });
      } catch (e) {
        if (e instanceof Offline) return this._wallet(this._state(), true);
        throw e;
      }
      s = this._state();
      const sent = new Set(batch.map((q) => q.idem_key));
      s.queue = s.queue.filter((q) => !sent.has(q.idem_key));
      this._remember(s, w);
      this._save(s);
    }
  }

  _allowance(s, offline, now = Date.now()) {
    const a = s.allowance;
    if (!a) return null;
    const usage = Array.isArray(s.usage) ? s.usage : [];
    const queuedMin = Math.floor(usage.filter((u) => !u.session).reduce((n, u) => n + u.seconds, 0) / 60);
    const expired = Boolean(a.validUntil) && now >= Date.parse(a.validUntil);
    const remainingMin = expired ? 0 : Math.max(0, a.remainingMin - queuedMin);
    let gate = a.gate;
    if (offline || queuedMin || expired || !gate) {
      const w = this._wallet(s, false);
      const points = Boolean(w && w.available > 0);
      if (!a.enabled) gate = { allow: points, reason: points ? "points" : "noPoints", paid: true };
      else if (a.gate?.reason === "debt" && !points) gate = { allow: false, reason: "debt", paid: false };
      else if (remainingMin > 0) gate = { allow: true, reason: "allowance", paid: false };
      else if (a.priceFactor != null && points) gate = { allow: true, reason: "points", paid: true };
      else gate = { allow: false, reason: "allowanceUsed", paid: false };
    }
    return { ...a, usedMin: a.usedMin + queuedMin, remainingMin, queuedMin, offline, expired, gate };
  }

  _rememberAllowance(s, a) {
    const { recorded, ...rest } = a;
    s.allowance = rest;
  }

  /** The last known allowance minus queued usage, with no network call (null if never fetched). */
  cachedAllowance() { return this._allowance(this._state(), false); }

  /** Today's allowance from Bounty, after sending queued usage. Offline: the cached one ({offline: true}) or null. */
  async allowance() {
    try {
      if ((this._state().usage ?? []).length) await this.flushUsage();
      const a = await this._req("GET", `${this.prefix}/allowance`);
      const s = this._state();
      this._rememberAllowance(s, a);
      this._save(s);
      return this._allowance(s, false);
    } catch (e) {
      if (e instanceof Offline) return this._allowance(this._state(), true);
      throw e;
    }
  }

  /** Allowance first: may usage start or continue, and is it paid in points? Without an allowance, the wallet. */
  async gate({ refresh = true } = {}) {
    const a = refresh ? await this.allowance() : this.cachedAllowance();
    if (a) return a.gate;
    const w = refresh ? await this.wallet() : this.cached();
    const ok = Boolean(w && w.canSpend);
    return { allow: ok, reason: ok ? "points" : "noPoints", paid: true };
  }

  /** Report usage (seconds of real use). Never lost: offline, it waits for the next flushUsage(). */
  async reportUsage(seconds, item = "", { key, at, session, send = true } = {}) {
    seconds = Math.round(seconds);
    if (!(seconds >= 1)) return this.cachedAllowance();
    const s = this._state();
    if (!Array.isArray(s.usage)) s.usage = [];
    const u = { item: String(item).slice(0, 200), seconds: Math.min(seconds, 86400), idem_key: key ?? uuid(), at: at ?? nowIso() };
    if (session) u.session = String(session).slice(0, 100);
    s.usage.push(u);
    this._save(s);
    return send ? this.flushUsage() : this.cachedAllowance();
  }

  /** Send queued usage. Returns the fresh allowance, or the cached one ({offline: true}). */
  flushUsage() {
    if (!this._flushingUsage) {
      this._flushingUsage = this._flushUsage().finally(() => { this._flushingUsage = null; });
    }
    return this._flushingUsage;
  }

  async _flushUsage() {
    for (;;) {
      let s = this._state();
      const batch = (s.usage ?? []).slice(0, 500);
      if (!batch.length) return this._allowance(s, false);
      let a;
      try {
        a = await this._req("POST", `${this.prefix}/usage`, { body: { usage: batch } });
      } catch (e) {
        if (e instanceof Offline) return this._allowance(this._state(), true);
        throw e;
      }
      s = this._state();
      const sent = new Set(batch.map((u) => u.idem_key));
      s.usage = (s.usage ?? []).filter((u) => !sent.has(u.idem_key));
      this._rememberAllowance(s, a);
      this._save(s);
    }
  }

  /** Start pairing: show `code` to the user, then `await pairing.wait()` for the token. */
  async pair(appName) {
    const r = await this._req("POST", `${this.prefix}/pair`, { auth: false, body: { name: appName } });
    return new Pairing(this, r.pairId, r.code, r.expiresIn ?? 600);
  }
}

class Pairing {
  constructor(bounty, pairId, code, expiresIn) {
    Object.assign(this, { bounty, pairId, code, expiresIn });
  }

  /** The token once approved, else null. Throws BountyError if declined or expired. */
  async poll() {
    const r = await this.bounty._req("POST", `${this.bounty.prefix}/pair/${encodeURIComponent(this.pairId)}/claim`, { auth: false });
    if (r.status === "approved") {
      this.bounty.token = r.token;
      return r.token;
    }
    return null;
  }

  async wait({ timeout = this.expiresIn * 1000, every = 2000, signal } = {}) {
    const end = Date.now() + timeout;
    for (;;) {
      if (signal?.aborted) throw new BountyError("Pairing was cancelled.");
      let token = null;
      try { token = await this.poll(); } catch (e) { if (!(e instanceof Offline)) throw e; }
      if (token) return token;
      if (Date.now() >= end) throw new BountyError("Pairing wasn't approved in time.");
      await new Promise((res) => setTimeout(res, every));
    }
  }
}

/**
 * Charge points for time in use and stop the app when they run out.
 * Feed it with tick(seconds) from your own clock, or start()/update()/stop() for wall time.
 */
class Meter {
  constructor(bounty, { minutesPerPoint, pointsPerMinute, item = "usage", flushEvery = 60, onExhausted, clock } = {}) {
    if ((minutesPerPoint == null) === (pointsPerMinute == null)) {
      throw new Error("Give exactly one of minutesPerPoint or pointsPerMinute.");
    }
    const ppm = pointsPerMinute ?? 1 / minutesPerPoint;
    if (!(ppm > 0)) throw new Error("The rate must be above 0.");
    this.bounty = bounty;
    this.rate = ppm / 60;
    this.item = item;
    this.flushEvery = flushEvery;
    this.onExhausted = onExhausted;
    this.clock = clock ?? (() => (globalThis.performance?.now?.() ?? Date.now()) / 1000);
    this.owed = 0;
    this.running = false;
    this._last = this.clock();
    this._lastFlush = this.clock();
    this._fired = false;
  }

  remaining() {
    const w = this.bounty.cached();
    return (w ? w.available : 0) - this.owed;
  }

  allowed() { return this.remaining() > 0; }

  /** Begin metering. Resolves false (and calls onExhausted) if there's nothing to spend. */
  async start() {
    if (!(await this.bounty.canSpend())) {
      this._exhaust();
      return false;
    }
    this._fired = false;
    this.running = true;
    this._last = this.clock();
    return true;
  }

  update() {
    if (!this.running) return;
    const t = this.clock();
    this.tick(t - this._last);
    this._last = t;
  }

  tick(seconds) {
    if (!(seconds > 0)) return;
    this.owed += seconds * this.rate;
    if (this.clock() - this._lastFlush >= this.flushEvery) this.flush();
    if (!this.allowed()) {
      this.flush();
      this._exhaust();
    }
  }

  async stop() {
    this.update();
    this.running = false;
    await this.flush();
  }

  /** Spend what's owed (whole hundredths). Safe to call often, e.g. on pagehide. */
  flush() {
    this._lastFlush = this.clock();
    const pts = Math.floor(this.owed * 100) / 100;
    if (pts <= 0) return this.bounty.flush(); // still waits for a send already in flight
    this.owed -= pts;
    return this.bounty.spend(pts, this.item).catch((e) => {
      console.warn("Bounty spend failed", e);
      return this.bounty.cached();
    });
  }

  _exhaust() {
    this.running = false;
    if (!this._fired) {
      this._fired = true;
      this.onExhausted?.();
    }
  }
}

global.BountySDK = { BountyError, NotPaired, MemoryStorage, Bounty, Pairing, Meter };
})(typeof window !== "undefined" ? window : globalThis);
