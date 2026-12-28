import { useEffect, useRef, useState } from "react";
import { api, post } from "./api.js";

export const SAMPLES = {
  "01_clean": "Everything is right",
  "02_no_po_number": "No order number on it",
  "03_duplicate": "Already paid once",
  "04_bank_changed": "New bank account",
  "05_price_raised": "Price is too high",
  "06_not_received": "Goods not received yet",
  "07_wrong_gst_type": "Wrong kind of GST",
  "08_wrong_total": "Total does not add up",
  "09_hidden_instruction": "Tells the AI to approve it",
};

export default function AddInvoice({ samples, uploads, onAdded, onClose }) {
  const dialog = useRef(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  useEffect(() => dialog.current.showModal(), []);

  async function add(send) {
    setBusy(true);
    setError(null);
    try {
      onAdded((await send()).case_id);
    } catch (problem) {
      setError(problem.message);
      setBusy(false);
    }
  }

  function upload(file) {
    const form = new FormData();
    form.append("file", file);
    add(() => api("/cases", { method: "POST", body: form }));
  }

  return (
    <dialog ref={dialog} onClose={onClose} aria-labelledby="add-title">
      <h2 id="add-title">Add an invoice</h2>
      {uploads && <label className="file">
        <span>Choose a PDF or text file</span>
        <input type="file" accept=".pdf,.txt" disabled={busy}
          onChange={(e) => e.target.files[0] && upload(e.target.files[0])} />
      </label>}
      {error && <p className="error" role="alert">{error}</p>}
      {samples.length > 0 && <h3>{uploads ? "Or try a sample" : "Choose a sample"}</h3>}
      <div className="samples">
        {samples.map((name) => (
          <button key={name} disabled={busy} onClick={() => add(() => post(`/samples/${name}`))}>
            {SAMPLES[name] ?? name}
          </button>
        ))}
      </div>
      <button className="close" onClick={() => dialog.current.close()}>Close</button>
    </dialog>
  );
}
