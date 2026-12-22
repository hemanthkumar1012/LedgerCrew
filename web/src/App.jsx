import { lazy, Suspense, useEffect, useState } from "react";
import { api, post, setKey, usePolling } from "./api.js";
import AddInvoice from "./AddInvoice.jsx";
import CaseView from "./CaseView.jsx";
import Orders from "./Orders.jsx";
import Results from "./Results.jsx";
import System from "./System.jsx";

const Replay = lazy(() => import("./Replay.jsx"));
const PAGES = ["orders", "tests", "system"];

const STATUS = {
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
  const [slow, setSlow] = useState(false);
  const [problem, setProblem] = useState(null);

  const load = () =>
    api("/info").then(
      (data) => {
        setInfo(data);
        setProblem(null);
      },
      setProblem,
    );
  useEffect(() => {
    load();
    const timer = setTimeout(() => setSlow(true), 2500);
    return () => clearTimeout(timer);
  }, []);

  if (problem?.status === 401) return <KeyForm onDone={load} />;
  if (problem)
    return (
      <main className="alone">
        <h1>LedgerCrew</h1>
        <p>{problem.message}</p>
        <button onClick={load}>Try again</button>
      </main>
    );
  if (info) return <Desk info={info} />;
  return slow ? (
    <main className="alone" role="status">
      <h1>LedgerCrew</h1>
      <p>The server is waking up. After a quiet time this can take about a minute.</p>
    </main>
  ) : null;
}

function KeyForm({ onDone }) {
  const [value, setValue] = useState("");
  const [tried, setTried] = useState(false);
  return (
    <main className="alone">
      <h1>LedgerCrew</h1>
      <form
        onSubmit={async (event) => {
          event.preventDefault();
          setKey(value.trim());
          await onDone();
          setTried(true);
        }}
      >
        <label htmlFor="key">Your reviewer key</label>
        <input id="key" type="password" value={value} autoFocus
          onChange={(e) => setValue(e.target.value)} />
        {tried && <p className="error">This key is not known. Ask your admin for the right one.</p>}
        <button className="main" disabled={!value.trim()}>Open</button>
      </form>
    </main>
  );
}

function Desk({ info }) {
  const page = useHash();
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
  const waiting = list?.filter((c) => c.status === "waiting").length;

  return (
    <div className={`desk ${caseId || PAGES.includes(page) ? "open" : ""}`}>
      <header>
        <a className="name" href="#/">LedgerCrew</a>
        <nav>
          <a href="#/" aria-current={page === "" || caseId ? "page" : undefined}>Invoices</a>
          <a href="#/orders" aria-current={page === "orders" ? "page" : undefined}>
            Purchase orders
          </a>
          <a href="#/tests" aria-current={page === "tests" ? "page" : undefined}>Test results</a>
          <a href="#/system" aria-current={page === "system" ? "page" : undefined}>System</a>
        </nav>
        <button className="main" onClick={() => setAdding(true)}>Add an invoice</button>
      </header>
      {info.scripted && (
        <p className="notice">
          Demo without AI: a fixed script plays the agents. The workflow, tools and rules are real.
        </p>
      )}
      <aside>
        <h2>{waiting ? `${waiting} need${waiting === 1 ? "s" : ""} your decision` : "Invoices"}</h2>
        {error && <p className="error">{error.message}</p>}
        {list?.length === 0 && <p className="quiet">Nothing here yet. Add an invoice to start.</p>}
        <ul>
          {list?.map((item) => (
            <li key={item.case_id}>
              <a href={`#/case/${item.case_id}`}
                aria-current={item.case_id === caseId ? "true" : undefined}>
                <strong>{item.supplier || item.name}</strong>
                <span className="amount">{money(item.total)}</span>
                <span className="quiet">{item.invoice_number || "Not read yet"}</span>
                <span className={`status ${statusOf(item).toLowerCase().replaceAll(" ", "-")}`}>
                  {statusOf(item)}
                </span>
              </a>
            </li>
          ))}
        </ul>
        {info.demo && list?.length > 0 && (
          <div className="again">
            <button onClick={startAgain}>Clear the demo</button>
            {resetError && <p className="error" role="alert">{resetError}</p>}
          </div>
        )}
      </aside>
      <main>
        {page === "orders" ? (
          <Orders />
        ) : page === "tests" ? (
          <Results />
        ) : page === "system" ? (
          <System />
        ) : caseId ? (
          <CaseView key={caseId} id={caseId} onChange={reload} />
        ) : (
          <Welcome empty={list?.length === 0} onAdd={() => setAdding(true)} />
        )}
      </main>
      {adding && (
        <AddInvoice samples={info.samples} uploads={info.uploads} onClose={() => setAdding(false)}
          onAdded={(id) => {
            setAdding(false);
            reload();
            location.hash = `/case/${id}`;
          }} />
      )}
    </div>
  );
}

function Welcome({ empty, onAdd }) {
  return (
    <section className="welcome">
      <div>
        <h1>Every invoice is checked before it is paid.</h1>
        <div>
          <p>
            One agent reads it, one finds the purchase order, one looks for fraud. Fixed rules check
            the money. If anything is wrong, the decision is yours.
          </p>
          {empty ? (
            <button className="main" onClick={onAdd}>Add an invoice</button>
          ) : (
            <p className="quiet">Open an invoice from the list to see what was found.</p>
          )}
        </div>
      </div>
      <Suspense fallback={<div className="stage" />}>
        <Replay />
      </Suspense>
    </section>
  );
}
