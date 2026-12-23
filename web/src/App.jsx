import { lazy, Suspense, useEffect, useState } from "react";
import { api, post, setKey, usePolling } from "./api.js";
import AddInvoice, { SAMPLES } from "./AddInvoice.jsx";
import CaseView from "./CaseView.jsx";
import Orders from "./Orders.jsx";
import Results from "./Results.jsx";
import System from "./System.jsx";

const Replay = lazy(() => import("./Replay.jsx"));
const WAKING = 180_000; // milliseconds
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

const slug = (item) => statusOf(item).toLowerCase().replaceAll(" ", "-");

/** Every state has its own sign, so it can be told apart without colours. */
export const Status = ({ item }) => <span className={`status ${slug(item)}`}>{statusOf(item)}</span>;

const TABS = [
  ["", "Invoices", "M6 3h12v18l-3-2-3 2-3-2-3 2zM9 8h6M9 12h6"],
  ["orders", "Orders", "M5 5h14v16H5zM9 3h6v4H9zM9 12h6M9 16h4"],
  ["tests", "Tests", "M4 12l5 5L20 6"],
  ["system", "System", "M3 12h4l3-8 4 16 3-8h4"],
];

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
    // The free server sleeps after a quiet time. Keep asking until it is awake.
    const giveUp = Date.now() + WAKING;
    let timer;
    let stopped = false;
    async function wake() {
      try {
        const data = await api("/info");
        if (!stopped) setInfo(data);
      } catch (error) {
        if (stopped) return;
        if (error.starting && Date.now() < giveUp) {
          setSlow(true);
          timer = setTimeout(wake, 3000);
        } else setProblem(error);
      }
    }
    wake();
    const late = setTimeout(() => setSlow(true), 2500);
    return () => {
      stopped = true;
      clearTimeout(timer);
      clearTimeout(late);
    };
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
    <main className="waking">
      <h1>LedgerCrew</h1>
      <p role="status">
        The free server is waking up. This can take a minute or two, and the page opens by itself.
        Until then, here is a recorded check.
      </p>
      <Suspense fallback={<div className="stage" />}>
        <Replay />
      </Suspense>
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
  const undecided = list?.filter((c) => c.status === "waiting") ?? [];
  const waiting = undecided.length;
  const added = (id) => {
    setAdding(false);
    reload();
    location.hash = `/case/${id}`;
  };

  return (
    <div className={`desk ${caseId || PAGES.includes(page) ? "open" : ""} ${list?.length ? "" : "empty"}`}>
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
                <Status item={item} />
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
          <CaseView key={caseId} id={caseId} onChange={reload}
            next={undecided.find((c) => c.case_id !== caseId)} />
        ) : (
          <Welcome next={undecided[0]} samples={info.samples} onAdded={added} />
        )}
      </main>
      {adding && (
        <AddInvoice samples={info.samples} uploads={info.uploads} onClose={() => setAdding(false)}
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
