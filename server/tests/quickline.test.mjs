import assert from "node:assert/strict";
import { test } from "node:test";
import { taskLine } from "../src/bounty/static/components/quickLine.js";

const at = (...a) => new Date(...a).toISOString();

test("every field becomes quick.py syntax, in local time", () => {
  assert.equal(taskLine({
    title: "Renew passport", due: at(2027, 0, 5, 18, 30), scheduledAt: at(2027, 0, 2, 9, 0), repeat: null,
    project: "Errands", section: "town", tags: ["admin", "has space"], priority: 2, points: 30, penalty: 5,
    effort: 60, dread: 3, firstStep: "find the old one",
  }), "Renew passport 2027-01-05 18:30 plan:2027-01-02@09:00 @Errands /town #admin p2 30p !5 ~60m d3 > find the old one");
});

test("only what is set; no priority word for P4; names quick.py can't read are left out", () => {
  assert.equal(taskLine({ title: " Gym ", due: at(2027, 0, 4, 18, 0), repeat: "weekly:MO,WE,FR", priority: 4, tags: [] }),
    "Gym 2027-01-04 18:00 weekly:MO,WE,FR");
  assert.equal(taskLine({ title: "Call", project: "Home stuff", section: "x" }), "Call");
  assert.equal(taskLine({ title: "Café", project: "Café_2" }), "Café @Café_2");
});
