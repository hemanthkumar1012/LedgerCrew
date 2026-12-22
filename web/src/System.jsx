import { usePolling } from "./api.js";

const seconds = (ms) => (ms == null ? "-" : `${(ms / 1000).toFixed(1)} s`);
const NAMES = { reader: "Reader", matcher: "Matcher", risk: "Risk" };
const STATUS = [
  ["queued", "In the queue"],
  ["running", "Being checked"],
  ["waiting", "Waiting for a person"],
  ["done", "Finished"],
  ["failed", "Stopped"],
];

export default function System() {
  const { data, error } = usePolling("/system", () => 3000);
  if (!data) return error ? <p className="error">{error.message}</p> : null;
  const { queue, last_day: day } = data;
  const all = STATUS.reduce((sum, [key]) => sum + data.status[key], 0);
  const agents = Object.keys(NAMES).filter((n) => data.agents[n]).map((n) => [n, data.agents[n]]);
  return (
    <section className="system">
      <a className="back" href="#/">All invoices</a>
      <h1>System</h1>
      {error && <p className="error">{error.message}</p>}
      {queue.error ? (
        <p className="error" role="alert">
          The queue cannot be reached. {queue.waiting.count} message{queue.waiting.count === 1 ? " is" : "s are"} saved
          in the database and will be sent when it is back.
        </p>
      ) : (
        <p>
          The queue is working ({queue.kind}).{" "}
          {queue.waiting.count > 0 && `${queue.waiting.count} messages are being sent.`}
        </p>
      )}

      <h2>Where the invoices are</h2>
      <div className="flow" role="table" aria-label="Invoices by state">
        {STATUS.map(([key, label]) => (
          <div role="row" key={key} className={key}>
            <span role="rowheader">{label}</span>
            <span className="bar" aria-hidden="true">
              <i style={{ transform: `scaleX(${all ? data.status[key] / all : 0})` }} />
            </span>
            <strong role="cell">{data.status[key]}</strong>
          </div>
        ))}
      </div>

      <h2>Time, last 24 hours</h2>
      {data.check_ms.count === 0 ? (
        <p className="quiet">No invoice was checked in the last 24 hours.</p>
      ) : (
        <div className="scroll">
          <table>
            <thead>
              <tr><th>Part</th><th>Runs</th><th>Half are faster than</th><th>95% are faster than</th><th>Failed</th></tr>
            </thead>
            <tbody>
              {agents.map(([name, a]) => (
                <tr key={name}>
                  <td>{NAMES[name]}</td><td>{a.count}</td><td>{seconds(a.p50)}</td>
                  <td>{seconds(a.p95)}</td><td className={a.failed ? "over" : ""}>{a.failed}</td>
                </tr>
              ))}
              <tr>
                <td>Whole check</td><td>{data.check_ms.count}</td><td>{seconds(data.check_ms.p50)}</td>
                <td>{seconds(data.check_ms.p95)}</td><td>{day["given up"] ?? 0}</td>
              </tr>
            </tbody>
          </table>
        </div>
      )}

      <h2>What keeps the work safe</h2>
      <ul className="facts">
        <li>An invoice and its queue message are saved together, so neither exists without the other.</li>
        <li>After {data.max_attempts} tries without success, an invoice stops and waits for a person.</li>
        <li>
          The history of each invoice is sealed entry by entry.{" "}
          {data.history_has_key
            ? "The seals use a secret key."
            : "No secret key is set on this server, so the seals only catch mistakes."}
        </li>
        <li>Workflow version {data.workflow}, saved in {data.database === "postgresql" ? "PostgreSQL" : "SQLite"}.</li>
      </ul>
    </section>
  );
}
