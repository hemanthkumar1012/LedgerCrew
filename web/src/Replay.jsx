import { useState } from "react";
import DeskView from "./DeskView.jsx";
import { item, orders } from "./recording.json";

/** One real check of a sample invoice, recorded with the scripted model, played on the desk. */
export default function Replay() {
  const [works, setWorks] = useState(true);
  if (!works) return null;
  return <DeskView item={item} orders={orders} play onBroken={() => setWorks(false)} />;
}
