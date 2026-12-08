import assert from "node:assert/strict";
import { test } from "node:test";
import { Bounty, Meter, MemoryStorage, NotPaired } from "../src/bounty.js";

/** A fake Bounty server implementing /api/v1 the way the real one does. */
function fakeServer({ balance = 0 } = {}) {
  const srv = { balance, seen: new Set(), online: true, pairs: new Map(), calls: 0, token: "bty_app_test" };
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
    if (path === "/api/v1/wallet") return reply(200, wallet());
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
