import { lazy, Suspense, useEffect, useState } from "react";
import { api, post } from "./api.js";

const Replay = lazy(() => import("./Replay.jsx"));

function Tour({ close }) {
  return <main className="tour">
    <div className="tourTop"><b>LedgerCrew / Recruiter demo</b>
      <button onClick={close}>Back to login</button></div>
    <h1>Why did this invoice stop?</h1>
    <p>The supplier charged ₹265 per ream. Order PO-1001 allows ₹250.
      Across 20 reams, that’s ₹300 extra before tax. A reviewer decides what happens next.</p>
    <Suspense fallback={<p role="status">Loading the 3D desk…</p>}><Replay /></Suspense>
    <p>Recorded sample · Scripted agents · Read only</p>
  </main>;
}

export default function Access({ onReady }) {
  const [visible, setVisible] = useState(false);
  const [signup, setSignup] = useState(false);
  const [tour, setTour] = useState(false);
  const [mode, setMode] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let stopped = false;
    try { sessionStorage.removeItem("ledgercrew-key"); } catch { /* Storage disabled */ }
    api("/session").then(async (session) => {
      if (stopped) return;
      setMode(session.personal ? "personal" : session.demo ? "demo" : "team");
      if (session.active) {
        const info = await api("/info");
        if (!stopped) onReady(info);
      }
    }).catch(() => { /* Submit retries a sleeping server. */ });
    return () => { stopped = true; };
  }, [onReady]);

  async function submit(event) {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(event.currentTarget));
    setError("");
    setBusy(true);
    try {
      if (signup && mode === null) {
        const session = await api("/session");
        setMode(session.personal ? "personal" : session.demo ? "demo" : "team");
        if (!session.demo && !session.personal) throw new Error("Enter your reviewer key to finish signup.");
      }
      await post(signup ? "/signup" : "/login", data);
      onReady(await api("/info"));
    } catch (problem) {
      setError(problem.message);
    } finally {
      setBusy(false);
    }
  }

  if (tour) return <Tour close={() => setTour(false)} />;
  return <main className="access">
    <div className="brand"><svg viewBox="0 0 40 40" aria-hidden="true">
      <rect width="40" height="40" rx="12" fill="#104e43"/>
      <path d="M10 11h20M10 18h12M10 25h6M21 26l4 4 7-10" stroke="#bcffda"
        strokeWidth="3" strokeLinecap="round" fill="none"/></svg>LedgerCrew</div>
    <section className="pitch">
      <h1>Catch invoice errors<br/>before you pay.</h1>
      <p>Compare invoice amounts with purchase orders and review price differences before approval.</p>
      <div className="papers" aria-hidden="true"><div className="receipt" aria-hidden="true">
        <div><strong>Invoice SS/26/213</strong><small>Needs review</small></div>
        <div>A4 copier paper <span>20 reams</span></div>
        <div><span>Order price · <b>₹250.00</b></span></div>
        <div>Invoiced price <b className="highlight">₹265.00</b></div>
        <div>Price difference <b>+ ₹300.00</b></div>
      </div><i className="lens">₹265.00</i></div>
    </section>
    <section className="gate" data-mode={signup ? "signup" : "login"}>
      <h2>{signup ? "Create account" : "Welcome back"}</h2>
      <p>{signup ? "Create your own invoice workspace." : "Sign in to your invoice workspace."}</p>
      <form onSubmit={submit}>
        <label>Email address<input name="email" type="email" required maxLength={254}
          placeholder="you@company.com" autoComplete="username" /></label>
        <div className="password"><label>Password<input name="password" type={visible ? "text" : "password"} required minLength={12} maxLength={256}
          placeholder="At least 12 characters" autoComplete={signup ? "new-password" : "current-password"} /></label>
          <button type="button" aria-label={visible ? "Hide password" : "Show password"} onClick={() => setVisible(!visible)}>{visible ? "Hide" : "Show"}</button></div>
        {signup && mode === "team" && <label>Reviewer key<input required name="invite"
          type="password" autoComplete="off" placeholder="Provided by your administrator" /></label>}
        {signup && mode === "personal" && <p>Only you can access your invoices. Storage on this free server is temporary.</p>}
        {signup && mode === "demo" && <p>Shared demo workspace. Use sample data only.</p>}
        {error && <p role="alert" className="error">{error}</p>}
        <button className="main" disabled={busy}>{busy ? "Please wait…" : signup ? "Create account" : "Sign in"} →</button>
      </form>
      <div className="switch">{signup ? "Already registered?" : "New to LedgerCrew?"}{" "}
        <button disabled={busy} onClick={() => { setVisible(false); setSignup(!signup); setError(""); }}>
          {signup ? "Sign in" : "Sign up"}</button></div>
      <button className="recruit" disabled={busy} onClick={() => setTour(true)}>
        <span aria-hidden="true">▷</span> Recruiter demo <span aria-hidden="true">↗</span>
      </button>
      <small>Interactive walkthrough · No account needed</small>
    </section>
  </main>;
}
