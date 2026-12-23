import { useEffect, useRef, useState } from "react";

const KEY = "ledgercrew-key";

function savedKey() {
  try {
    return sessionStorage.getItem(KEY) || "";
  } catch {
    return "";
  }
}

let key = savedKey();

export function setKey(value) {
  key = value;
  try {
    sessionStorage.setItem(KEY, value);
  } catch {
    // Private windows can block storage. The key then lasts until the page is closed.
  }
}

export async function api(path, options = {}) {
  let response;
  try {
    response = await fetch(`/api${path}`, {
      ...options,
      headers: { ...options.headers, "X-Reviewer-Key": key },
    });
  } catch {
    throw new Error("The server cannot be reached. Check your connection and try again.");
  }
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = typeof body?.detail === "string" ? body.detail : null;
    // A sleeping server answers like this until it has started.
    const starting = !detail && [502, 503, 504].includes(response.status);
    const error = new Error(detail || (starting
      ? "The server is starting. Try again in a moment."
      : `The server had a problem (${response.status}). Try again.`));
    error.status = response.status;
    error.starting = starting;
    throw error;
  }
  return body;
}

export const post = (path, body) =>
  api(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body ?? {}),
  });

/** Loads a path again and again. `every(data)` gives the pause in milliseconds. */
export function usePolling(path, every) {
  const [state, setState] = useState({ data: null, error: null });
  const [round, setRound] = useState(0);
  const pause = useRef(every);
  pause.current = every;

  useEffect(() => setState({ data: null, error: null }), [path]);
  useEffect(() => {
    let timer;
    let stopped = false;
    async function load() {
      let data = null;
      try {
        data = await api(path);
        if (!stopped) setState({ data, error: null });
      } catch (error) {
        if (!stopped) setState((old) => ({ ...old, error }));
      }
      if (!stopped) timer = setTimeout(load, data ? pause.current(data) : 4000);
    }
    load();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [path, round]);
  return { ...state, reload: () => setRound((n) => n + 1) };
}
