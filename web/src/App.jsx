import { lazy, Suspense, useEffect, useState } from "react";
import { api, post, usePolling } from "./api.js";
import Dashboard from "./Dashboard.jsx";
import { money } from "./invoices.js";
import { Status } from "./Status.jsx";
import Access from "./Access.jsx";
import AddInvoice, { SAMPLES } from "./AddInvoice.jsx";
import CaseView from "./CaseView.jsx";
import Orders from "./Orders.jsx";
import Results from "./Results.jsx";
import System from "./System.jsx";

const Replay = lazy(() => import("./Replay.jsx"));
const PAGES = ["orders", "tests", "system"];

const TABS = [
  ["", "Invoices", "M6 3h12v18l-3-2-3 2-3-2-3 2zM9 8h6M9 12h6"],
  ["orders", "Orders", "M5 5h14v16H5zM9 3h6v4H9zM9 12h6M9 16h4"],
  ["tests", "Tests", "M4 12l5 5L20 6"],
  ["system", "System", "M3 12h4l3-8 4 16 3-8h4"],
];

function useHash() {
  const [hash, setHash] = useState(location.hash);
  useEffect(() => {
    const change = () => setHash(location.hash);
    addEventListener("hashchange", change);
    return () => removeEventListener("hashchange", change);
  }, []);
  return hash.replace(/^#\/?/, "");
}

export default function App() {
  const [info, setInfo] = useState(null);
  if (!info) return <Access onReady={setInfo} />;
  return <Desk info={info} />;
}

function Desk({ info }) {
  const page = useHash();
  useEffect(() => {
    window.scrollTo({ top: 0, behavior: "auto" });
  }, [page]);
  const [query, setQuery] = useState("");
  const [adding, setAdding] = useState(false);
  const { data: list, error, reload } = usePolling("/cases", (rows) =>
    rows.some((r) => r.status === "queued" || r.status === "running") ? 1200 : 5000,
  );
  const [resetError, setResetError] = useState(null);
  async function startAgain() {
    try {
      await post("/demo/reset");
      setResetError(null);
      location.hash = "/";
      reload();
    } catch (problem) {
      setResetError(problem.message);
    }
  }
  const caseId = page.startsWith("case/") ? page.slice(5) : null;
  const home = info.personal && !caseId && !PAGES.includes(page);
  const undecided = list?.filter((c) => c.status === "waiting") ?? [];
  const waiting = undecided.length;
  const added = (id) => {
    setAdding(false);
    reload();
    location.hash = `/case/${id}`;
  };

  return (
    <div className={`desk ${home ? "dashboard" : ""} ${caseId || PAGES.includes(page) ? "open" : ""} ${list?.length ? "" : "empty"}`}>
      <header>
        <a className="name" href="#/">LedgerCrew</a>
        <nav>
          {TABS.map(([name, title, path]) => (
            <a key={name} href={`#/${name}`}
              aria-current={page === name || (!name && caseId) ? "page" : undefined}>
              <svg viewBox="0 0 24 24" aria-hidden="true"><path d={path} /></svg>
              {title}
            </a>
          ))}
        </nav>
        <button className="exit" onClick={async () => {
          try {
            await post("/logout");
            history.replaceState(null, "", location.pathname);
            location.reload();
          } catch (error) {
            setResetError(error.message);
          }
        }}>Sign out</button>
        <button className="main" onClick={() => setAdding(true)}>Add an invoice</button>
      </header>
      {resetError && <p className="notice error" role="alert">{resetError}</p>}
      {!resetError && info.personal && (
        <p className="notice">Private workspace · Only you can see your invoices {info.persistent ? "· Saved in PostgreSQL" : "· Temporary storage"}</p>
      )}
      {!resetError && !info.personal && info.scripted && (
        <p className="notice">
          Demo without AI: a fixed script plays the agents. The workflow, tools and rules are real.
        </p>
      )}
      {!home && <aside>
        <h2>{waiting ? `${waiting} need${waiting === 1 ? "s" : ""} your decision` : "Invoices"}</h2>
        {error && <p className="error">{error.message}</p>}
        {list?.length === 0 && <p className="quiet">Nothing here yet. Add an invoice to start.</p>}
        <ul>
          {list?.map((item) => (
            <li key={item.case_id}>
              <a href={`#/case/${item.case_id}`}
                aria-current={item.case_id === caseId ? "true" : undefined}>
                <strong>{item.label || item.supplier || item.name}</strong>
                <span className="amount">{money(item.total)}</span>
                <span className="quiet">{item.invoice_number || "Not read yet"}</span>
                <Status item={item} />
              </a>
            </li>
          ))}
        </ul>
        {info.demo && list?.length > 0 && (
          <div className="again">
            <button onClick={startAgain}>Clear the demo</button>
          </div>
        )}
      </aside>}
      <main key={page}>
        {page === "orders" ? (
          <Orders />
        ) : page === "tests" ? (
          <Results />
        ) : page === "system" ? (
          <System />
        ) : caseId ? (
          <CaseView personal={info.personal} key={caseId} id={caseId} onChange={reload}
            next={undecided.find((c) => c.case_id !== caseId)} />
        ) : (
          info.personal ? (
            <Dashboard info={info} list={list} error={error} onAdd={setAdding}
              query={query} setQuery={setQuery} />
          ) : <Welcome next={undecided[0]} samples={info.samples} onAdded={added} />
        )}
      </main>
      {adding && (
        <AddInvoice dropped={Array.isArray(adding) ? adding : null} samples={info.samples} uploads={info.uploads} onClose={() => setAdding(false)}
          onAdded={added} />
      )}
    </div>
  );
}

const QUICK = ["01_clean", "05_price_raised", "09_hidden_instruction"];

function Welcome({ next, samples, onAdded }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  async function start(name) {
    setBusy(true);
    setError(null);
    try {
      onAdded((await post(`/samples/${name}`)).case_id);
    } catch (problem) {
      setError(problem.message);
      setBusy(false);
    }
  }
  return (
    <section className="welcome">
      <div>
        <h1>Every invoice is checked before it is paid.</h1>
        <div>
          <p>
            Three AI agents read and match it. Fixed rules check the money. If anything is wrong,
            the decision is yours.
          </p>
          {next && (
            <a className="button" href={`#/case/${next.case_id}`}>
              Decide about {next.supplier || next.name}
            </a>
          )}
          <h2>Try one</h2>
          <div className="quick">
            {QUICK.filter((name) => samples.includes(name)).map((name) => (
              <button key={name} disabled={busy} onClick={() => start(name)}>{SAMPLES[name]}</button>
            ))}
          </div>
          {error && <p className="error" role="alert">{error}</p>}
        </div>
      </div>
      <Suspense fallback={<div className="stage" />}>
        <Replay />
      </Suspense>
    </section>
  );
}
