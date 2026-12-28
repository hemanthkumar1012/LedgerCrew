import { useEffect, useRef, useState } from "react";
import { api } from "./api.js";

export function PdfActions({ id }) {
  const url = `/api/cases/${encodeURIComponent(id)}/pdf`;
  return (
    <div className="pdf-actions">
      <a href={url} target="_blank" rel="noopener noreferrer">View PDF ↗</a>
      <a href={`${url}?download=true`} download>Download PDF ↓</a>
    </div>
  );
}

function Library({ onClose }) {
  const dialog = useRef(null);
  const [files, setFiles] = useState(null);
  const [error, setError] = useState("");
  const [search, setSearch] = useState("");

  useEffect(() => {
    dialog.current.showModal();
    api("/pdfs").then(setFiles).catch(problem => setError(problem.message));
  }, []);

  const term = search.trim().toLowerCase();
  const matches = files?.filter(file =>
    [file.name, file.label].some(value => value?.toLowerCase().includes(term)));

  return (
    <dialog className="pdf-library" ref={dialog} onClose={onClose} aria-labelledby="library-title">
      <div className="library-heading">
        <h2 id="library-title">Saved PDFs</h2>
        <button onClick={() => dialog.current.close()}>Close</button>
      </div>
      <input type="search" aria-label="Search saved PDFs" placeholder="Find a filename or label"
        value={search} onChange={e => setSearch(e.target.value)} />
      {error && <p role="alert" className="error">{error}</p>}
      {!files && !error && <p role="status">Loading your PDFs…</p>}
      {files?.length === 0 && <p>New PDF uploads will appear here. Earlier uploads only have extracted text.</p>}
      {files?.length > 0 && !matches.length && <p role="status">No matching PDFs.</p>}
      <ul>
        {matches?.map(file => (
          <li key={file.case_id}>
            <a href={`#/case/${file.case_id}`}>{file.label || file.name}</a>
            <small>{file.label && file.name + " · "}{new Date(file.created * 1000).toLocaleDateString("en-IN")}</small>
            <PdfActions id={file.case_id} />
          </li>
        ))}
      </ul>
    </dialog>
  );
}

export default function PdfLibrary() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button onClick={() => setOpen(true)}>Saved PDFs</button>
      {open && <Library onClose={() => setOpen(false)} />}
    </>
  );
}
