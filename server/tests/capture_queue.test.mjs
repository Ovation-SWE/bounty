import assert from "node:assert/strict";
import { test } from "node:test";
import { createQueue, flush, uuid } from "../src/bounty/static/capture-queue.js";

const store = () => {
  const m = new Map();
  return { getItem: (k) => m.get(k) ?? null, setItem: (k, v) => m.set(k, v) };
};
const ok = (data = {}) => ({ status: 200, data });

test("uuid works without crypto.randomUUID (plain http)", () => {
  const id = uuid({ getRandomValues: (b) => b.fill(7) });
  assert.match(id, /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
  assert.match(uuid({}), /^[0-9a-f-]{36}$/);
  assert.notEqual(uuid({}), uuid({}));
});

test("the queue keeps order, survives a reload and records when a line was typed", () => {
  const s = store();
  const q = createQueue(s);
  q.push("a", new Date("2026-12-08T10:00:00Z"));
  q.push("b");
  const again = createQueue(s).all();
  assert.deepEqual(again.map((i) => i.text), ["a", "b"]);
  assert.equal(again[0].at, "2026-12-08T10:00:00.000Z");
  assert.notEqual(again[0].key, again[1].key);
  assert.equal(createQueue({ getItem: () => "not json", setItem() {} }).size(), 0);
});

test("flush sends in order and empties the queue", async () => {
  const q = createQueue(store());
  q.push("a"); q.push("b");
  const seen = [];
  const r = await flush(q, async (i) => { seen.push(i.text); return ok({ id: seen.length }); });
  assert.deepEqual(seen, ["a", "b"]);
  assert.equal(r.sent.length, 2); assert.equal(q.size(), 0); assert.equal(r.stalled, false);
});

test("offline: nothing is lost and later lines wait behind the first", async () => {
  const q = createQueue(store());
  q.push("a"); q.push("b");
  const calls = [];
  const r = await flush(q, async (i) => { calls.push(i.text); throw new TypeError("Failed to fetch"); });
  assert.deepEqual(calls, ["a"]);
  assert.equal(r.stalled, true); assert.equal(q.size(), 2);
  const r2 = await flush(q, async () => ok());
  assert.equal(r2.sent.length, 2); assert.equal(q.size(), 0);
});

test("logged out and server errors keep the queue; a refused line is dropped and reported", async () => {
  const q = createQueue(store());
  q.push("a"); q.push("bad"); q.push("c");
  let r = await flush(q, async () => ({ status: 401, data: {} }));
  assert.equal(r.needsLogin, true); assert.equal(q.size(), 3);
  r = await flush(q, async () => ({ status: 503, data: {} }));
  assert.equal(r.stalled, true); assert.equal(q.size(), 3);
  r = await flush(q, async (i) => (i.text === "bad" ? { status: 400, data: { detail: "Type something" } } : ok()));
  assert.equal(r.dropped.length, 1); assert.equal(r.dropped[0].error, "Type something");
  assert.equal(r.sent.length, 2); assert.equal(q.size(), 0);
});

test("a flush already running isn't started twice", async () => {
  const q = createQueue(store());
  q.push("a");
  let release;
  const slow = flush(q, () => new Promise((res) => { release = () => res(ok()); }));
  const second = await flush(q, async () => ok());
  assert.equal(second.stalled, true); assert.equal(second.sent.length, 0);
  release();
  assert.equal((await slow).sent.length, 1);
});
