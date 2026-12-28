import { usePolling } from "./api.js";

export default function Orders() {
  const { data, error } = usePolling("/orders", () => 5000);
  return (
    <section className="orders">
      <a className="back" href="#/">All invoices</a>
      <h1>Purchase orders</h1>
      <p>An invoice can only be approved automatically for goods that are received and not yet billed.</p>
      {error && <p className="error">{error.message}</p>}
      {data?.length === 0 && <p>No purchase orders in this workspace.</p>}
      {data?.map((order) => (
        <div className="order" key={order.po_number}>
          <h2>{order.po_number} <span>{order.vendor}</span></h2>
          <div className="scroll">
            <table>
              <thead>
                <tr>
                  <th>Item</th><th>Price</th><th>Ordered</th><th>Received</th><th>Billed</th>
                  <th>Left to bill</th>
                </tr>
              </thead>
              <tbody>
                {order.lines.map((l) => (
                  <tr key={l.description}>
                    <td>{l.description}</td><td>{l.price}</td><td>{l.ordered}</td>
                    <td>{l.received}</td><td>{l.billed}</td>
                    <td className={l.received < l.billed ? "over" : ""}>{l.received - l.billed}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ))}
    </section>
  );
}
