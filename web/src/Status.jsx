import { statusOf } from "./invoices.js";

const slug = (item) => statusOf(item).toLowerCase().replaceAll(" ", "-");

/** Every state has its own sign, so it can be told apart without colours. */
export const Status = ({ item }) => <span className={`status ${slug(item)}`}>{statusOf(item)}</span>;
