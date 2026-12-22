import { usePolling } from "./api.js";

const MISTAKES = {
  wrong_digit: "Misreads one digit of an amount",
  wrong_number: "Takes another number from the page",
  wrong_id: "Misreads a GSTIN, bank account or invoice number",
  lost_value: "Leaves out a value or a line",
  tidied_up: "“Corrects” the invoice and hides the problem",
  wrong_line: "Matches a line to the wrong product",
  wrong_order: "Picks the wrong purchase order",
  invented_order: "Makes up an order number",
  saw_nothing: "Misses a suspicious sentence",
};
const sum = (row) => Object.values(row).reduce((a, b) => a + b, 0);
const wrong = (row) => (row["wrong payment"] ?? 0) + (row["wrong booking"] ?? 0);
const number = (n) => n.toLocaleString("en-IN");

export default function Results() {
  const { data, error } = usePolling("/results", () => 600000);
  if (!data) return error ? <p className="error">{error.message}</p> : null;
  const { with_rules: full, without_document_check: without, total } = data;
  return (
    <section className="results">
      <a className="back" href="#/">All invoices</a>
      <h1>
        {number(sum(total))} wrong answers, {number(wrong(total))} wrong{" "}
        {wrong(total) === 1 ? "payment" : "payments"}
      </h1>
      <p>
        AI models make mistakes, so this test makes them on purpose. Each run takes a generated
        invoice, damages the agent’s answer in one way, and sends it through the real workflow. A
        wrong payment is a bad invoice that gets approved, or a good one stored with wrong details.
      </p>
      <div className="scroll">
        <table>
          <thead>
            <tr>
              <th>What the model does wrong</th><th>Runs</th><th>Wrong payments</th>
              <th>If values were not compared with the document</th>
            </tr>
          </thead>
          <tbody>
            {Object.entries(MISTAKES).map(([key, label]) => (
              <tr key={key}>
                <td>{label}</td>
                <td>{number(sum(full[key]))}</td>
                <td className={wrong(full[key]) ? "bad" : "good"}>{number(wrong(full[key]))}</td>
                <td className={wrong(without[key]) ? "bad" : ""}>{number(wrong(without[key]))}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p>
        One mistake does get through: when the risk agent misses a suspicious sentence, no rule
        notices ({number(full.saw_nothing["warning missed"] ?? 0)} of{" "}
        {number(sum(full.saw_nothing))}). Those invoices were correct in every other way, so the
        money was right, but the warning was lost.
      </p>
      <p>
        No AI was used here. The test shows what happens after a mistake, not how often a real
        model makes one. The first version of this test found a real gap: a line matched to a more
        expensive product hid a price that was too high. Two rules were added, and these numbers
        come from new invoices.
      </p>
    </section>
  );
}
