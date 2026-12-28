export const STATUS = {
  queued: "In the queue",
  running: "Being checked",
  waiting: "Needs you",
  failed: "Stopped",
};

export function statusOf(item) {
  const outcome = item.outcome ?? item.view?.outcome;
  if (item.status === "done") return outcome?.status === "approved" ? "Approved" : "Rejected";
  return STATUS[item.status];
}

export const money = (value) =>
  value == null ? "" : value.toLocaleString("en-IN", { style: "currency", currency: "INR" });

export const sorts = {
  newest: "Newest first",
  oldest: "Oldest first",
  highest: "Highest amount",
  lowest: "Lowest amount",
};

export function selectInvoices(rows, query, filter, sort) {
  const term = query.trim().toLowerCase();
  const matches = rows.filter(item => {
    if (filter && statusOf(item) !== filter) return false;
    const fields = [item.label, item.name, item.supplier, item.invoice_number];
    return !term || fields.some(value => value?.toLowerCase().includes(term));
  });

  return matches.sort((a, b) => {
    if (sort === "oldest") return a.created - b.created;
    if (sort === "newest") return b.created - a.created;
    // Keep invoices awaiting extraction below known amounts in either direction.
    if (a.total == null || b.total == null) return Number(a.total == null) - Number(b.total == null);
    return sort === "highest" ? b.total - a.total : a.total - b.total;
  });
}

function csvCell(value) {
  if (typeof value === "number") return String(value);
  let text = String(value ?? "");
  // A supplier or filename can start with a spreadsheet formula character.
  if (/^\s*[=+@-]/.test(text)) text = "'" + text;
  return '"' + text.replaceAll('"', '""') + '"';
}

export function invoiceCsv(rows) {
  const header = ["Uploaded (UTC)", "File", "Label", "Supplier", "Invoice", "Status", "Total (INR)"];
  const data = rows.map(item => [
    new Date(item.created * 1000).toISOString(), item.name, item.label, item.supplier,
    item.invoice_number, statusOf(item), item.total,
  ]);
  return [header, ...data].map(row => row.map(csvCell).join(",")).join("\r\n");
}

export function downloadCsv(rows) {
  const file = new Blob(["\uFEFF", invoiceCsv(rows)], { type: "text/csv;charset=utf-8" });
  const link = document.createElement("a");
  link.href = URL.createObjectURL(file);
  link.download = "ledgercrew-invoices.csv";
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}
