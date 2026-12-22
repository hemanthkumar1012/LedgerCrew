import { usePolling } from "./api.js";

const time = new Intl.DateTimeFormat("en-IN", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit", second: "2-digit" });

const PROBLEMS = 3;

function detailOf({ what, detail }) {
  if (what === "asked a person") {
    const names = detail.problems ?? [];
    const more = names.length - PROBLEMS;
    return names.slice(0, PROBLEMS).join(", ").replaceAll("_", " ") + (more > 0 ? ` and ${more} more` : "");
  }
  if (what === "answered") return [detail.action, detail.note].filter(Boolean).join(": ");
  if (what === "started" && detail.attempt > 1) return `try ${detail.attempt}`;
  if (what === "given up") return `after ${detail.tries} tries`;
  return detail.error ?? detail.name ?? "";
}

/** Everything that happened, and whether somebody changed the record later. */
export default function History({ id }) {
  const { data, error } = usePolling(`/cases/${id}/history`, () => 5000);
  if (error) return <p className="error">{error.message}</p>;
  if (!data) return null;
  if (!data.entries.length)
    return <p className="quiet">This invoice was added before the history was kept.</p>;
  return (
    <>
      <p className={data.intact ? "quiet" : "error"} role={data.intact ? undefined : "alert"}>
        {data.intact
          ? "Every entry is sealed with the one before it. The seals fit, so nothing was changed."
          : `Entry ${data.broken_at} was changed or removed after it was written.`}
      </p>
      <ol className="history">
        {data.entries.map((e) => (
          <li key={e.number} className={!data.intact && e.number >= data.broken_at ? "bad" : ""}>
            <time dateTime={new Date(e.at * 1000).toISOString()}>{time.format(e.at * 1000)}</time>
            <span>
              <strong>{e.who}</strong> {e.what}
              {detailOf(e) && <small>{detailOf(e)}</small>}
            </span>
          </li>
        ))}
      </ol>
    </>
  );
}
