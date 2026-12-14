import assert from "node:assert/strict";
import { test } from "node:test";
import { Bounty, Meter, MemoryStorage, NotPaired } from "../src/bounty.js";

/** A fake Bounty server implementing /api/v1 the way the real one does. */
function fakeServer({ balance = 0, budget = 0 } = {}) {
  const srv = { balance, seen: new Set(), online: true, pairs: new Map(), calls: 0, token: "bty_app_test",
    budget, usedSec: 0, pointsExtend: true, validUntil: "2999-01-01T00:00:00Z" };
  srv.fetch = async (url, init) => {
    srv.calls++;
    if (!srv.online) throw new TypeError("fetch failed");
    const path = new URL(url).pathname;
    const body = init.body ? JSON.parse(init.body) : null;
    const reply = (status, data) => ({ ok: status < 400, status, json: async () => data });
    const wallet = () => ({ balance: Math.round(srv.balance * 100) / 100, canSpend: srv.balance > 0, pending: 0, asOf: "now" });
    if (path === "/api/v1/pair") {
      srv.pairs.set("p1", "pending");
      return reply(200, { pairId: "p1", code: "123456", expiresIn: 600 });
    }
    if (path === "/api/v1/pair/p1/claim") {
      return srv.pairs.get("p1") === "approved" ? reply(200, { status: "approved", token: srv.token })
        : reply(200, { status: "pending" });
    }
    if (init.headers.Authorization !== `Bearer ${srv.token}`) return reply(401, { detail: "not paired" });
    const allowance = () => {
      const enabled = srv.budget > 0;
      const remainingMin = Math.max(0, srv.budget - Math.floor(srv.usedSec / 60));
      const gate = !enabled ? { allow: srv.balance > 0, reason: srv.balance > 0 ? "points" : "noPoints", paid: true }
        : remainingMin > 0 ? { allow: true, reason: "allowance", paid: false }
          : srv.pointsExtend && srv.balance > 0 ? { allow: true, reason: "points", paid: true }
            : { allow: false, reason: "allowanceUsed", paid: false };
      return { enabled, day: "2026-12-11", budgetMin: srv.budget, usedMin: Math.floor(srv.usedSec / 60), remainingMin,
        band: "open", message: "Open", validUntil: srv.validUntil, gate, bundles: [],
        ...(srv.pointsExtend ? { priceFactor: 1.5 } : {}) };
    };
    if (path === "/api/v1/wallet") return reply(200, wallet());
    if (path === "/api/v1/allowance") return reply(200, allowance());
    if (path === "/api/v1/usage") {
      let recorded = 0;
      for (const u of body.usage) {
        if (srv.seen.has(u.idem_key)) continue;
        srv.seen.add(u.idem_key);
        if (!u.session) srv.usedSec += u.seconds;
        recorded++;
      }
      return reply(200, { ...allowance(), recorded });
    }
    if (path === "/api/v1/spend") {
      let recorded = 0;
      for (const s of body.spends) {
        if (srv.seen.has(s.idem_key)) continue;
        srv.seen.add(s.idem_key);
        srv.balance -= s.points;
        recorded++;
      }
      return reply(200, { ...wallet(), recorded });
    }
    return reply(404, { detail: "nope" });
  };
  return srv;
}

const make = (srv, storage = new MemoryStorage()) =>
  new Bounty({ url: "http://bounty", token: srv.token, storage, fetch: srv.fetch, device: "test" });

test("pairing returns the token once approved", async () => {
  const srv = fakeServer();
  const b = new Bounty({ url: "http://bounty", fetch: srv.fetch });
  const p = await b.pair("App");
  assert.equal(p.code, "123456");
  assert.equal(await p.poll(), null);
  srv.pairs.set("p1", "approved");
  assert.equal(await p.wait({ every: 1 }), srv.token);
  assert.ok(b.paired);
});

test("unpaired calls throw NotPaired", async () => {
  const srv = fakeServer();
  await assert.rejects(new Bounty({ url: "http://bounty", fetch: srv.fetch }).wallet(), NotPaired);
  await assert.rejects(new Bounty({ url: "http://bounty", token: "bty_app_bad", fetch: srv.fetch }).wallet(), NotPaired);
});

test("hard gate at zero", async () => {
  const srv = fakeServer({ balance: 0 });
  const b = make(srv);
  assert.equal(await b.canSpend(), false);
  srv.balance = 5;
  assert.equal(await b.canSpend(), true);
});

test("offline spends queue, gate on the cached balance, and reconcile once", async () => {
  const srv = fakeServer({ balance: 5 });
  const storage = new MemoryStorage();
  const b = make(srv, storage);
  assert.equal((await b.wallet()).balance, 5);
  srv.online = false;
  let w = await b.spend(2, "listening");
  assert.ok(w.offline);
  assert.equal(w.available, 3);
  w = await b.spend(4, "listening");
  assert.equal(w.canSpend, false);
  assert.equal(await b.canSpend(), false);
  assert.equal(await b.wallet() === null, false);

  srv.online = true;
  const b2 = make(srv, storage); // a reload, same storage
  w = await b2.wallet();
  assert.equal(w.balance, -1);
  assert.equal(w.queued, 0);
  assert.equal(srv.balance, -1);
  await b2.flush();
  assert.equal(srv.balance, -1);
});

test("no cache while offline means no", async () => {
  const srv = fakeServer({ balance: 5 });
  srv.online = false;
  const b = make(srv);
  assert.equal(await b.wallet(), null);
  assert.equal(await b.canSpend(), false);
});

test("concurrent flushes send each spend once", async () => {
  const srv = fakeServer({ balance: 10 });
  const b = make(srv);
  await Promise.all([b.spend(1, "a"), b.spend(1, "b"), b.flush(), b.flush()]);
  assert.equal(srv.balance, 8);
});

test("meter batches every minute and stops at zero", async () => {
  const srv = fakeServer({ balance: 1 });
  const b = make(srv);
  let t = 0;
  let hits = 0;
  const m = new Meter(b, { minutesPerPoint: 3, item: "listening", onExhausted: () => hits++, clock: () => t });
  assert.equal(await m.start(), true);
  for (let i = 0; i < 11; i++) { t += 5; m.update(); }
  await b.flush();
  assert.equal(srv.balance, 1);
  t += 5; m.update();
  await b.flush();
  assert.ok(Math.abs(srv.balance - 0.67) < 1e-9);
  while (!hits && t < 1000) { t += 5; m.update(); await b.flush(); }
  assert.equal(hits, 1);
  assert.ok(t >= 180 && t <= 185, `ran out at ${t}s`);
  assert.equal(m.running, false);
  assert.equal(await m.start(), false);
  assert.equal(hits, 1);
});

test("meter tick mode", async () => {
  const srv = fakeServer({ balance: 10 });
  const b = make(srv);
  await b.wallet();
  const m = new Meter(b, { pointsPerMinute: 1, clock: () => 0 });
  m.tick(30);
  m.tick(30);
  await m.stop();
  assert.equal(srv.balance, 9);
});

test("meter rate validation", () => {
  const b = make(fakeServer());
  assert.throws(() => new Meter(b, {}));
  assert.throws(() => new Meter(b, { minutesPerPoint: 3, pointsPerMinute: 1 }));
});

test("a proxy's 502-504 counts as offline, and the prefix is used", async () => {
  const seen = [];
  const fetch = async (url) => { seen.push(new URL(url).pathname); return { ok: false, status: 503, json: async () => ({}) }; };
  const heads = [];
  const b = new Bounty({ url: "http://app", prefix: "/api/bounty", auth: false, fetch: async (u, init) => { heads.push(init.headers.Authorization); return fetch(u); } });
  const w = await b.spend(1, "a");
  assert.equal(w, null); // no cached wallet yet; the spend stays queued
  assert.equal(b._state().queue.length, 1);
  assert.deepEqual(seen, ["/api/bounty/spend"]);
  assert.deepEqual(heads, [undefined]);
});

test("allowance first: the gate, usage counted once, points past the allowance", async () => {
  const srv = fakeServer({ balance: 0, budget: 10 });
  const b = make(srv);
  let a = await b.allowance();
  assert.equal(a.remainingMin, 10);
  assert.deepEqual(await b.gate(), { allow: true, reason: "allowance", paid: false });
  a = await b.reportUsage(300, "listening", { key: "u1" });
  assert.equal(a.usedMin, 5);
  await b.reportUsage(300, "listening", { key: "u1" }); // a retry counts once
  assert.equal(srv.usedSec, 300);
  await b.reportUsage(300, "listening");
  assert.deepEqual(await b.gate(), { allow: false, reason: "allowanceUsed", paid: false });
  srv.balance = 3;
  assert.deepEqual(await b.gate(), { allow: true, reason: "points", paid: true });
});

test("allowance offline: queued usage comes off the cached minutes and is sent once", async () => {
  const srv = fakeServer({ balance: 0, budget: 10 });
  const storage = new MemoryStorage();
  const b = make(srv, storage);
  await b.allowance();
  srv.online = false;
  let a = await b.reportUsage(240, "listening");
  assert.ok(a.offline);
  assert.equal(a.remainingMin, 6);
  assert.equal(a.queuedMin, 4);
  assert.equal((await b.gate()).allow, true);
  a = await b.reportUsage(400, "listening");
  assert.equal(a.remainingMin, 0);
  assert.deepEqual(await b.gate(), { allow: false, reason: "allowanceUsed", paid: false });
  srv.online = true;
  a = await make(srv, storage).allowance();
  assert.equal(srv.usedSec, 640);
  assert.equal(a.queuedMin, 0);
  assert.equal(a.offline, false);
});

test("allowance past validUntil assumes no minutes; without an allowance the wallet decides", async () => {
  const srv = fakeServer({ balance: 0, budget: 10 });
  srv.validUntil = "2000-01-01T00:00:00Z";
  const b = make(srv);
  const a = await b.allowance();
  assert.equal(a.expired, true);
  assert.equal(a.remainingMin, 0);
  const off = fakeServer({ balance: 2 });
  off.online = false;
  const c = make(off);
  assert.deepEqual(await c.gate(), { allow: false, reason: "noPoints", paid: true });
  off.online = true;
  assert.deepEqual(await make(off).gate(), { allow: true, reason: "points", paid: true });
});
