import test from "node:test";
import assert from "node:assert/strict";
import { selectInvoices, invoiceCsv } from "../src/invoices.js";

const rows = [
  { name: "one.txt", created: 2, status: "waiting", label: "Rent", total: 0 },
  { name: "two.pdf", created: 3, status: "queued", total: null },
  { name: "three.pdf", created: 1, status: "done", outcome: { status: "approved" }, total: 50 },
];

test("sort known amounts first without changing the polling result", () => {
  const sorted = order => selectInvoices(rows, "", "", order).map(item => item.created);
  assert.deepEqual(sorted("lowest"), [2, 1, 3]);
  assert.deepEqual(sorted("highest"), [1, 2, 3]);
  assert.deepEqual(sorted("oldest"), [1, 2, 3]);
  assert.deepEqual(sorted("newest"), [3, 2, 1]);
  assert.deepEqual(rows.map(item => item.created), [2, 3, 1]);
});

test("combine search and status before exporting", () => {
  assert.deepEqual(selectInvoices(rows, " RENT ", "Needs you", "newest"), [rows[0]]);
  const csv = invoiceCsv(selectInvoices(rows, "pdf", "Approved", "newest"));
  assert.match(csv, /three.pdf/);
  assert.doesNotMatch(csv, /two.pdf/);
});

test("escape quotes and neutralize spreadsheet formulas", () => {
  const csv = invoiceCsv([{ ...rows[0], label: '=SUM(1,2)', supplier: 'A, "B"' }]);
  assert.ok(csv.includes(`"'=SUM(1,2)"`));
  assert.ok(csv.includes('"A, ""B"""'));
  assert.ok(csv.endsWith(",0"));
});
