import { useEffect, useRef, useState } from "react";
import { api } from "./api.js";
import { beatsOf, captionOf } from "./progress.js";
import { Desk } from "./desk.js";

const reduced = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

/**
 * The case as a 3D desk. A case that is opened after it was finished shows its last state at once.
 * `orders` can be given for a recording, otherwise they are loaded.
 */
export default function DeskView({ item, orders: given, play = false, onBroken }) {
  const box = useRef(null);
  const canvas = useRef(null);
  const desk = useRef(null);
  const [beat, setBeat] = useState(null);
  const [raised, setRaised] = useState(false);
  const [orders, setOrders] = useState(given ?? null);
  const { view, status, document: text } = item;
  const po = view.match?.po_number;
  const live = status === "queued" || status === "running";

  useEffect(() => {
    let made;
    try {
      made = new Desk(canvas.current, { text, onBeat: setBeat, onRaise: setRaised });
    } catch {
      onBroken?.(); // no WebGL here
      return;
    }
    desk.current = made;
    made.still = reduced();
    const lost = (event) => {
      event.preventDefault();
      if (!made.gone) onBroken?.();
    };
    const node = canvas.current;
    node.addEventListener("webglcontextlost", lost);
    const size = new ResizeObserver(([entry]) => {
      const { width, height } = entry.contentRect;
      if (width && height) made.resize(width, height);
    });
    size.observe(box.current);
    const seen = new IntersectionObserver(([entry]) => made.setVisible(entry.isIntersecting));
    seen.observe(box.current);
    // The sheets are drawn with the font of the page, which may still be loading.
    document.fonts?.load('800 74px "Schibsted Grotesk Variable"').then(() => {
      if (made.gone) return;
      made.drawInvoice();
      made.orderName = undefined;
      made.refresh?.();
      made.wake();
    });
    return () => {
      node.removeEventListener("webglcontextlost", lost);
      size.disconnect();
      seen.disconnect();
      made.dispose();
      desk.current = null;
    };
  }, [text]);

  useEffect(() => {
    if (given || !po) return;
    let current = true;
    api("/orders").then((all) => current && setOrders(all), () => {});
    return () => (current = false);
  }, [po, given]);

  const started = useRef(false);
  const state = JSON.stringify([view.steps?.length, status, view.findings, view.match, view.outcome]);
  useEffect(() => {
    const made = desk.current;
    if (!made) return;
    made.refresh = () => {
      const lines = view.invoice?.lines ?? [];
      made.show(
        beatsOf(item),
        {
          findings: view.findings ?? [],
          matches: (view.match?.line_matches ?? []).map((m) => ({
            line: lines[m.invoice_line - 1]?.description ?? "\u0000",
            po_line: m.po_line,
          })),
          order: orders?.find((o) => o.po_number === po) ?? null,
        },
        !started.current && !live && !play,
      );
      started.current = true;
    };
    made.refresh();
  }, [state, orders, text]);

  const lookAt = (event) => {
    if (event.pointerType !== "mouse" || desk.current.still) return;
    const area = box.current.getBoundingClientRect();
    desk.current.lookAt.set(
      ((event.clientX - area.left) / area.width) * 2 - 1,
      1 - ((event.clientY - area.top) / area.height) * 2,
    );
    desk.current.wake();
  };
  const pick = (event) => {
    const area = box.current.getBoundingClientRect();
    const x = ((event.clientX - area.left) / area.width) * 2 - 1;
    const y = 1 - ((event.clientY - area.top) / area.height) * 2;
    if (raised || desk.current.hit(x, y)) desk.current.raise(!raised);
  };

  const asking = beat?.kind === "ask";
  return (
    <figure className="scene">
      <div className="stage" ref={box}>
        <canvas ref={canvas} aria-hidden="true" onClick={pick} onPointerMove={lookAt}
          onPointerLeave={() => {
            desk.current?.lookAt.set(0, 0);
            desk.current?.wake();
          }} />
      </div>
      <figcaption>
        <span>{captionOf(beat, item)}</span>
        {!asking && (
          <button onClick={() => desk.current.raise(!raised)}>
            {raised ? "Put it down" : "Look closer"}
          </button>
        )}
        {!live && !reduced() && <button onClick={() => desk.current.replay()}>Play again</button>}
      </figcaption>
    </figure>
  );
}
