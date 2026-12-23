import assert from "node:assert/strict";
import { test } from "node:test";
import { beatsOf, marksOf, stepsOf, workingNow } from "../src/progress.js";
import recording from "../src/recording.json" with { type: "json" };

const says = (...pairs) => pairs.map(([who, text]) => ({ who, text }));
const kinds = (item) => beatsOf(item).map((b) => b.kind + (b.done ? "" : "..."));
const begin = says(["supervisor", "next: reader"], ["reader", "read invoice 1"],
  ["supervisor", "next: matcher, risk"]);
const stopped = [...begin, ...says(["matcher", "fits"], ["risk", "nothing"],
  ["supervisor", "next: decide"], ["rules", "found 1 problem, a person must decide"])];

test("nothing is shown before it happened", () => {
  assert.deepEqual(kinds({ status: "queued", view: {} }), ["tray..."]);
  assert.deepEqual(kinds({ status: "running", view: { steps: begin.slice(0, 1) } }), ["tray", "read..."]);
  assert.deepEqual(kinds({ status: "running", view: { steps: begin } }), ["tray", "read", "check..."]);
});

test("one finished agent of two is not enough", () => {
  const steps = [...begin, ...says(["risk", "nothing"])];
  assert.deepEqual(kinds({ status: "running", view: { steps } }), ["tray", "read", "check..."]);
  assert.deepEqual(workingNow(steps), ["matcher"]);
});

test("a person, an answer and a stamp", () => {
  const before = ["tray", "read", "check", "rules", "ask"];
  assert.deepEqual(kinds({ status: "waiting", view: { steps: stopped } }), before);
  assert.deepEqual(kinds({ status: "queued", view: { steps: stopped } }), [...before, "answered..."]);
  const steps = [...stopped, ...says(["person", "Asha: approve"], ["ledger", "saved as approved"])];
  const done = { status: "done", view: { steps, outcome: { status: "approved" } } };
  assert.deepEqual(kinds(done), [...before, "answered", "stamp"]);
});

test("a beat keeps its place while the case goes on", () => {
  let old = [];
  for (let n = 0; n <= stopped.length; n++) {
    const now = kinds({ status: "running", view: { steps: stopped.slice(0, n) } }).map((k) => k.replace("...", ""));
    assert.deepEqual(now.slice(0, old.length).filter((k) => k !== "answered"), old.filter((k) => k !== "answered"));
    old = now;
  }
});

test("a finding marks the right line", () => {
  const lines = ["Total: 5", "Taxable total: 5", "Total: 5"];
  assert.deepEqual(marksOf(lines.slice(1), [{ mark: "\nTotal: 5" }, { mark: null }]), { 1: [1] });
});

test("the recording on the start page is a real, unfinished case", () => {
  assert.equal(kinds(recording.item).at(-1), "ask");
  assert.equal(Object.keys(marksOf(recording.item.document.split("\n"), recording.item.view.findings)).length, 1);
});

test("the step bar points at the right beats", () => {
  const steps = [...stopped, ...says(["person", "Asha: reject"], ["ledger", "saved as rejected"])];
  const beats = beatsOf({ status: "done", view: { steps, outcome: { status: "rejected" } } });
  const bar = stepsOf(beats);
  assert.deepEqual(bar.map((s) => s.name), ["Read", "Match", "Check", "Decide", "Rejected"]);
  assert.deepEqual(bar.map((s) => beats[s.at].kind), ["read", "check", "rules", "ask", "stamp"]);
});
