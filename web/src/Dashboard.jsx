import PdfLibrary from "./PdfLibrary.jsx";
import { useState } from "react";
import { STATUS, downloadCsv, money, selectInvoices, sorts, statusOf } from "./invoices.js";
import { Status } from "./Status.jsx";

function UploadTarget({ empty, onAdd }) {
  return (
    <button className="upload-target" onClick={() => onAdd(true)}
      onDragOver={event => event.preventDefault()}
      onDrop={event => {
        event.preventDefault();
        if (event.dataTransfer.files.length) onAdd(Array.from(event.dataTransfer.files));
      }}>
      <svg width="38" height="38" viewBox="0 0 32 32" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">
        <path d="M16 22V4m-7 7 7-7 7 7M5 19v8h22v-8" /></svg>
      {empty ? "Upload your first invoice" : "Upload an invoice"}
      <small>Drop a PDF or TXT file here · Up to 2 MB</small>
    </button>
  );
}


const statuses = [...Object.values(STATUS), "Approved", "Rejected"];

function usePreference(key, choices, fallback) {
  const [value, setValue] = useState(() => {
    try {
      const saved = sessionStorage.getItem(key);
      if (choices.includes(saved)) return saved;
    } catch {
      // Storage can be disabled in a private window.
    }
    return fallback;
  });

  function change(next) {
    setValue(next);
    try {
      sessionStorage.setItem(key, next);
    } catch {
      // The current view still works without storage.
    }
  }
  return [value, change];
}

function InvoiceRow({ item, index }) {
  const date = new Date(item.created * 1000).toLocaleDateString("en-IN");
  return (
    <a className="invoice-line" href={`#/case/${item.case_id}`} style={{ "--step": Math.min(index, 5) }}>
      <span>
        <strong>{item.label || item.supplier || item.name}</strong>
        <small>{item.invoice_number || "Number pending"} · {date}</small>
      </span>
      <Status item={item} />
      <b>{money(item.total) || "—"}</b>
    </a>
  );
}

export default function Dashboard({ info, list, error, onAdd, query, setQuery }) {
  const [filter, setFilter] = usePreference("ledgercrew.status", statuses, "");
  const [sort, setSort] = usePreference("ledgercrew.sort", Object.keys(sorts), "newest");
  const rows = list ?? [];
  const matches = selectInvoices(rows, query, filter, sort);
  const amounts = matches.map(item => item.total).filter(Number.isFinite);
  const total = amounts.reduce((sum, amount) => sum + amount, 0);
  const cards = [
    { title: "All invoices", status: "" },
    { title: "Awaiting review", status: STATUS.waiting },
    { title: "Approved", status: "Approved" },
  ];

  function showStatus(status) {
    setFilter(status);
    setQuery("");
  }

  return (
    <section className="private-home">
      <div className="overview-title">
        <div className="library-heading"><h1>Invoice overview</h1><PdfLibrary /></div>
        <p className="quiet">Your 100 most recent invoices</p>
      </div>
      {error && <p role="alert" className="error">{error.message}</p>}
      <div className="counts">
        {cards.map(({ title, status }) => {
          const count = status ? rows.filter(item => statusOf(item) === status).length : rows.length;
          return (
            <button key={title} aria-pressed={filter === status} onClick={() => showStatus(status)}>
              {title}<strong key={count}>{list ? count : "—"}</strong>
            </button>
          );
        })}
      </div>
      {rows.length > 0 && (
        <section className="inbox">
          <div className="search-tools">
            <input type="search" value={query} placeholder="Find label, supplier or invoice"
              aria-label="Search invoices" onChange={event => setQuery(event.target.value)} />
            <select aria-label="Invoice status" value={filter} onChange={event => setFilter(event.target.value)}>
              <option value="">All statuses</option>
              {statuses.map(label => <option key={label}>{label}</option>)}
            </select>
            <select aria-label="Sort invoices" value={sort} onChange={event => setSort(event.target.value)}>
              {Object.entries(sorts).map(([key, name]) => <option key={key} value={key}>{name}</option>)}
            </select>
          </div>
          <div className="export-bar">
            <p role="status">{matches.length} of {rows.length} invoices
              {amounts.length > 0 && <strong> · {money(total)} across {amounts.length} with totals</strong>}
            </p>
            <button disabled={!matches.length} onClick={() => downloadCsv(matches)}>Export CSV ↓</button>
          </div>
          {!matches.length && <button onClick={() => showStatus("")}>Clear filters</button>}
          {matches.map((item, index) => (
            <InvoiceRow key={filter + item.case_id} item={item} index={index} />
          ))}
        </section>
      )}
      {info.uploads && <UploadTarget empty={list?.length === 0} onAdd={onAdd} />}
      {info.scripted && <p className="quiet">Check the extracted details before approval. The reader uses fixed rules for structured text.</p>}
      <p className="quiet">{info.persistent
        ? "New PDF uploads are saved in your private library. Keep a separate backup of important files."
        : "Server restarts can clear accounts and files. Keep your originals."}</p>
    </section>
  );
}
