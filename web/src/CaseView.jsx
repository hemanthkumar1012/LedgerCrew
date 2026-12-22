import { lazy, Suspense, useRef, useState } from "react";
import { post, usePolling } from "./api.js";
import { money, statusOf } from "./App.jsx";
import History from "./History.jsx";
import { marksOf, workingNow } from "./progress.js";

const DeskView = lazy(() => import("./DeskView.jsx"));

const AGENTS = {
  supervisor: "Supervisor",
  question: "Supervisor",
  reader: "Reader",
  matcher: "Matcher",
  risk: "Risk",
  rules: "Rules",
  person: "Decision",
  ledger: "Ledger",
  memory: "Memory",
};
const TOOLS = {
  get_purchase_order: "opened the order",
  find_orders_for_vendor: "searched the supplier's orders",
  get_vendor: "looked up the supplier",
  search_vendors: "searched suppliers",
  past_invoices: "read earlier invoices",
  recall_notes: "read earlier decisions",
};

// The choice stays while the page is open.
let chosen = null;
let broken = false;

/** The desk shows work in progress. To decide, and on a small screen, the text is easier to read. */
function firstView(status) {
  if (broken || matchMedia("(prefers-reduced-motion: reduce)").matches) return "text";
  if (chosen) return chosen;
  if (active(status)) return "desk";
  return status === "waiting" || matchMedia("(max-width: 760px)").matches ? "text" : "desk";
}

const active = (status) => status === "queued" || status === "running";

export default function CaseView({ id, onChange }) {
  const { data, error, reload } = usePolling(`/cases/${id}`, (c) =>
    active(c.status) ? 700 : 5000,
  );
  const [look, setLook] = useState(null);
  const [story, setStory] = useState(false);
  const first = useRef(null);
  if (!data) return error ? <p className="error">{error.message}</p> : null;
  const { view, status } = data;
  first.current ??= { look: firstView(status), outcome: !!view.outcome };
  const shown = broken ? "text" : (look ?? first.current.look);
  const choose = (name) => setLook((chosen = name));
  const findings = view.findings ?? [];
  const refresh = () => {
    reload();
    onChange();
  };

  return (
    <article className="case">
      <a className="back" href="#/">All invoices</a>
      <div className="head">
        <h1>{view.invoice?.supplier_name || data.name}</h1>
        <p>
          <span className="amount">{money(view.invoice?.total)}</span>
          <span className={`status ${statusOf(data).toLowerCase().replaceAll(" ", "-")}`}>
            {statusOf(data)}
          </span>
        </p>
      </div>
      <div className="document">
        {!broken && (
          <div className="views" role="group" aria-label="Show the invoice as">
            <button aria-pressed={shown === "desk"} onClick={() => choose("desk")}>Desk</button>
            <button aria-pressed={shown === "text"} onClick={() => choose("text")}>Text</button>
          </div>
        )}
        {shown === "desk" ? (
          <Suspense fallback={<div className="stage" />}>
            <DeskView item={data} onBroken={() => {
              broken = true;
              setLook("text");
            }} />
          </Suspense>
        ) : (
          <Paper text={data.document} findings={findings} outcome={view.outcome}
            fresh={!first.current.outcome} />
        )}
      </div>
      <div className="side">
        {status === "failed" && <Failed id={id} error={data.error} onDone={refresh} />}
        {findings.length > 0 && (
          <section>
            <h2>{findings.length === 1 ? "1 problem" : `${findings.length} problems`}</h2>
            <ol className="findings">
              {findings.map((f, i) => <li key={i}>{f.message}</li>)}
            </ol>
          </section>
        )}
        {view.notes?.length > 0 && (
          <section className="notes">
            <h2>Earlier decisions for this supplier</h2>
            {view.notes.map((n) => <p key={n.case_id}>{n.text}</p>)}
          </section>
        )}
        {status === "waiting" && (
          <Decide key={view.question} id={id} view={view} onDone={refresh} />
        )}
        <Team steps={view.steps ?? []} status={status} />
        <details className="story" onToggle={(e) => setStory(e.currentTarget.open)}>
          <summary>History of this invoice</summary>
          {story && <History id={id} />}
        </details>
      </div>
    </article>
  );
}

/** The invoice as written, with a red line under everything that has a problem. */
function Paper({ text, findings, outcome, fresh }) {
  const lines = text.split("\n");
  const marks = marksOf(lines, findings);
  return (
    <div className="paper" tabIndex={0} role="region" aria-label="Invoice">
      {outcome && <p className={`stamp ${outcome.status} ${fresh ? "fresh" : ""}`}>{outcome.status}</p>}
      {lines.map((line, i) => (
        <div key={i} className={marks[i] ? "line marked" : "line"}>
          <span>{line || " "}</span>
          {marks[i]?.map((n) => (
            <b key={n} aria-label={`Problem ${n}`}>{n}</b>
          ))}
        </div>
      ))}
    </div>
  );
}

/** 1240 ms -> "1.2 s", and tokens when a real model was used. */
function cost(step) {
  if (step.ms == null) return null;
  const tokens = step.tokens_in + step.tokens_out;
  const time = `${(step.ms / 1000).toFixed(1)} s`;
  return tokens ? `${time}, ${tokens.toLocaleString("en-IN")} tokens` : time;
}

function Team({ steps, status }) {
  const working = workingNow(steps);
  const shown = steps.filter((s) => s.who !== "supervisor");
  return (
    <section aria-live="polite">
      <h2>What the team did</h2>
      <ul className="team">
        {shown.map((s, i) => (
          <li key={i} className={s.text.startsWith("failed") ? "bad" : ""}>
            <strong>{AGENTS[s.who]}</strong>
            <span>
              {s.text}
              {s.tools?.length > 0 && (
                <small>{[...new Set(s.tools)].map((t) => TOOLS[t] ?? t).join(", ")}</small>
              )}
            </span>
            <small className="cost">{cost(s)}</small>
          </li>
        ))}
        {status === "queued" && (
          <li className="working"><strong>Team</strong><span>waiting for a free worker</span></li>
        )}
        {status === "running" &&
          (working.length ? working : ["ledger"]).map((name) => (
            <li key={name} className="working">
              <strong>{AGENTS[name]}</strong>
              <span>working</span>
            </li>
          ))}
      </ul>
    </section>
  );
}

function useSend(onDone) {
  const [state, setState] = useState({ busy: false, error: null });
  async function send(path, body) {
    setState({ busy: true, error: null });
    try {
      await post(path, body);
      setState({ busy: false, error: null });
      onDone();
    } catch (problem) {
      setState({ busy: false, error: problem.message });
      if (problem.status === 409) onDone();
    }
  }
  return { ...state, send };
}

function Decide({ id, view, onDone }) {
  const [note, setNote] = useState("");
  const [order, setOrder] = useState("");
  const { busy, error, send } = useSend(onDone);
  const answer = (action, extra) =>
    send(`/cases/${id}/answer`, { question: view.question, action, note, ...extra });

  return (
    <section className="decide">
      <h2>Your decision</h2>
      {view.refused && <p className="error">Not saved: {view.refused.replace(/\.$/, "")}.</p>}
      <label htmlFor="note">Reason (kept for the next invoice from this supplier)</label>
      <textarea id="note" rows={2} maxLength={500} value={note}
        onChange={(e) => setNote(e.target.value)} />
      <div className="buttons">
        <button className="main" disabled={busy || !note.trim()} onClick={() => answer("approve")}>
          Approve
        </button>
        <button className="danger" disabled={busy} onClick={() => answer("reject")}>Reject</button>
        {!note.trim() && <span className="quiet">Approving needs a reason.</span>}
      </div>
      {view.invoice && (
        <details>
          <summary>Wrong purchase order?</summary>
          <form onSubmit={(e) => {
            e.preventDefault();
            answer("correct", { po_number: order });
          }}>
            <label htmlFor="order">Right order number</label>
            <input id="order" value={order} placeholder="PO-1001"
              onChange={(e) => setOrder(e.target.value)} />
            <button disabled={busy || !order.trim()}>Check again</button>
          </form>
        </details>
      )}
      {error && <p className="error" role="alert">{error}</p>}
    </section>
  );
}

function Failed({ id, error: reason, onDone }) {
  const { busy, error, send } = useSend(onDone);
  return (
    <section>
      <h2>The check stopped</h2>
      <p className="error">{reason}</p>
      <button disabled={busy} onClick={() => send(`/cases/${id}/retry`)}>Try again</button>
      {error && <p className="error">{error}</p>}
    </section>
  );
}
