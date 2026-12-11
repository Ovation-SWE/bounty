import assert from "node:assert/strict";
import { test } from "node:test";
import { atTime, onDay, pointsDown, pointsUp, priorityDown, priorityUp } from "../src/bounty/static/components/pickers.js";

test("priority cycles up from none to P1, then wraps", () => {
  assert.deepEqual([4, 3, 2, 1].map(priorityUp), [3, 2, 1, 4]);
  assert.deepEqual([4, 3, 2, 1].map(priorityDown), [1, 4, 3, 2]);
});

test("points step along the effort scale and wrap at both ends", () => {
  assert.equal(pointsUp(5), 8);
  assert.equal(pointsUp(6), 8); // between steps: the next one up
  assert.equal(pointsUp(50), 1);
  assert.equal(pointsDown(6), 5);
  assert.equal(pointsDown(1), 50);
  assert.equal(pointsDown(0.5), 50);
});

test("a day keeps the time; a time keeps the day", () => {
  const due = new Date(2026, 0, 5, 9, 30).toISOString();
  const d = onDay(due, new Date(2026, 0, 9));
  assert.deepEqual([d.getDate(), d.getHours(), d.getMinutes()], [9, 9, 30]);
  const none = onDay(null, new Date(2026, 0, 9));
  assert.equal(none.getHours(), 18);
  const t = atTime(due, 15, 45);
  assert.deepEqual([t.getDate(), t.getHours(), t.getMinutes()], [5, 15, 45]);
  const stuck = atTime(due, 8, 0, new Date(2026, 0, 12));
  assert.deepEqual([stuck.getDate(), stuck.getHours()], [12, 8]);
  const later = atTime(null, 0, 0); // no day: today, or tomorrow once that time has passed
  assert.ok(later > new Date());
});
