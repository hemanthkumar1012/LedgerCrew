import { useEffect, useRef, useState } from "react";
import { api } from "./api.js";
import { beatsOf, captionOf, stepsOf } from "./progress.js";
import { Desk } from "./desk.js";

const OBJECTS = {
  reader: ["Reader", "An AI agent. It copies the invoice into fields."],
  matcher: ["Matcher", "An AI agent. It finds the purchase order and joins the matching lines."],
  risk: ["Risk", "An AI agent. It looks through earlier invoices for anything suspicious."],
  rules: ["Rules", "Plain code, no AI. It compares every amount and marks what is wrong."],
  stamp: ["Decision", "Clean invoices are approved by the rules. For all others a person decides."],
};
const VIEWS = { follow: "Follow", top: "Top", side: "Side" };

const reduced = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

/**
 * The case as a 3D desk. A case that is opened after it was finished shows its last state at once.
 * `orders` can be given for a recording, otherwise they are loaded.
 */
export default function DeskView({ item, orders: given, play = false, onBroken }) {
  const box = useRef(null);
  const canvas = useRef(null);
  const desk = useRef(null);
  const labels = useRef({});
  const pointer = useRef(null);
  const [angle, setAngle] = useState("follow");
  const [{ beat, at }, setBeat] = useState({ beat: null, at: -1 });
  const [raised, setRaised] = useState(false);
  const [orders, setOrders] = useState(given ?? null);
  const { view, status, document: text } = item;
  const po = view.match?.po_number;
  const live = status === "queued" || status === "running";

  useEffect(() => {
    let made;
    try {
      made = new Desk(canvas.current, {
        text, labels: labels.current, onRaise: setRaised,
        onBeat: (now, place) => setBeat({ beat: now, at: place }),
      });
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

  /** The object under the pointer. */
  const under = (event) => {
    const area = box.current.getBoundingClientRect();
    return desk.current?.hit(
      ((event.clientX - area.left) / area.width) * 2 - 1,
      1 - ((event.clientY - area.top) / area.height) * 2,
    );
  };
  const down = (event) => {
    pointer.current = { x: event.clientX, y: event.clientY, far: 0 };
    event.currentTarget.setPointerCapture(event.pointerId);
  };
  const move = (event) => {
    const last = pointer.current;
    if (!last) {
      if (event.pointerType === "mouse") canvas.current.style.cursor = under(event) ? "pointer" : "grab";
      return;
    }
    const dx = event.clientX - last.x, dy = event.clientY - last.y;
    last.far += Math.abs(dx) + Math.abs(dy);
    last.x = event.clientX;
    last.y = event.clientY;
    // On a touch screen, up and down belongs to scrolling the page.
    if (last.far > 6) desk.current.turn(dx, event.pointerType === "mouse" ? dy : 0);
  };
  const up = (event) => {
    const last = pointer.current;
    pointer.current = null;
    if (!last || last.far > 6) return;
    const name = under(event);
    if (raised || name === "invoice") desk.current.raise(!raised);
    else desk.current.ask(name);
  };

  /** Do something on the desk and make sure it can be seen. */
  const watch = (act) => {
    act();
    box.current.scrollIntoView({ block: "nearest", behavior: reduced() ? "auto" : "smooth" });
  };

  const steps = stepsOf(beatsOf(item));
  const current = steps.findLastIndex((s) => s.at <= at);
  const asking = beat?.kind === "ask";
  return (
    <figure className="scene">
      <div className="stage" ref={box}>
        <canvas ref={canvas} aria-hidden="true" onPointerDown={down} onPointerMove={move}
          onPointerUp={up} onPointerCancel={() => (pointer.current = null)} />
        {Object.entries(OBJECTS).map(([name, [title, what]]) => (
          <div key={name} className="tag" aria-hidden="true" ref={(node) => {
            if (node) labels.current[name] = node;
          }}>
            <strong>{title}</strong>
            <span>{what}</span>
          </div>
        ))}
        <div className="views angles" role="group" aria-label="Camera">
          {Object.entries(VIEWS).map(([name, title]) => (
            <button key={name} aria-pressed={angle === name} onClick={() => {
              setAngle(name);
              desk.current.setView(name);
            }}>{title}</button>
          ))}
        </div>
      </div>
      {steps.length > 0 && (
        <ol className="rail">
          {steps.map((step, i) => (
            <li key={step.at} className={i < current ? "past" : ""}>
              <button aria-current={i === current ? "step" : undefined}
                onClick={() => watch(() => desk.current.jump(step.at))}>{step.name}</button>
            </li>
          ))}
        </ol>
      )}
      <figcaption>
        <span>
          {captionOf(beat, item)}
          <small>Drag to turn it. Tap an object to see what it does.</small>
        </span>
        {!asking && (
          <button onClick={() => watch(() => desk.current.raise(!raised))}>
            {raised ? "Put it down" : "Look closer"}
          </button>
        )}
        {!live && !reduced() && <button onClick={() => watch(() => desk.current.replay())}>Play again</button>}
      </figcaption>
    </figure>
  );
}
