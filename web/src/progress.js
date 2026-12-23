// What the team has done so far, read from the saved steps of a case.
// The 3D desk, the caption and the list of steps all use this, so they cannot disagree.

const workers = { reader: "read", decide: "rules" };

/** One entry per decision of the supervisor, plus the parts where a person or nobody works. */
export function beatsOf({ view = {}, status }) {
  const beats = [{ kind: "tray", who: [], done: status !== "queued" || !!view.steps?.length }];
  let current = null;
  for (const step of view.steps ?? []) {
    if (step.who === "supervisor") {
      if (current) current.done = true;
      const who = step.text.replace("next: ", "").split(", ");
      current = { kind: workers[who[0]] ?? "check", who, finished: [], done: false };
      beats.push(current);
    } else if (step.who === "rules") {
      if (current) current.done = true;
      if (/person must decide/.test(step.text)) beats.push({ kind: "ask", who: [], done: true });
      current = null;
    } else if (step.who === "person") {
      if (beats.at(-1).kind !== "answered") beats.push({ kind: "answered", who: [], done: true });
      beats.at(-1).done = true;
    } else if (current) {
      current.finished.push(step.who);
      current.done = current.who.every((name) => current.finished.includes(name));
    }
  }
  if (beats.at(-1).kind === "ask" && status !== "waiting" && status !== "failed")
    beats.push({ kind: "answered", who: [], done: status === "done" });
  if (status === "done" && view.outcome)
    beats.push({ kind: "stamp", who: [], done: true, result: view.outcome.status });
  return beats;
}

/** Names of the agents that work at this moment. */
export function workingNow(steps) {
  const at = steps.findLastIndex((s) => s.who === "supervisor");
  const next = steps[at]?.text.replace("next: ", "").split(", ") ?? [];
  const finished = steps.slice(at + 1).map((s) => s.who);
  return next
    .map((name) => (name === "decide" ? "rules" : name))
    .filter((name) => !finished.includes(name));
}

/** Which line of the invoice each finding belongs to: {line: [finding numbers]}. */
export function marksOf(lines, findings) {
  const marks = {};
  findings.forEach((finding, i) => {
    if (!finding.mark) return;
    const wanted = finding.mark.trim();
    // A mark that starts with a new line must be at the start of a line.
    const at = lines.findIndex((l) =>
      finding.mark.startsWith("\n") ? l.trimStart().startsWith(wanted) : l.includes(wanted),
    );
    if (at >= 0) (marks[at] ??= []).push(i + 1);
  });
  return marks;
}

/** Steps for the bar under the desk, with their place among the beats. */
export function stepsOf(beats) {
  const names = { read: "Read", check: "Match", rules: "Check", ask: "Decide" };
  return beats.flatMap((beat, at) => {
    if (beat.kind === "stamp") return [{ at, name: beat.result === "approved" ? "Approved" : "Rejected" }];
    return names[beat.kind] ? [{ at, name: names[beat.kind] }] : [];
  });
}

export function captionOf(beat, { view = {}, status }) {
  const problems = view.findings?.length ?? 0;
  switch (beat?.kind) {
    case "tray":
      return status === "queued" ? "In the tray, waiting for a free worker." : "Taken from the tray.";
    case "read":
      return "The reader copies the invoice into fields.";
    case "check":
      if (beat.who.length > 1)
        return "The matcher looks for the purchase order. Risk goes through earlier invoices.";
      return beat.who[0] === "risk"
        ? "Risk goes through earlier invoices."
        : "The matcher looks for the purchase order.";
    case "rules":
      return problems
        ? `Fixed rules compare every amount. ${problems} problem${problems === 1 ? "" : "s"} found.`
        : "Fixed rules compare every amount.";
    case "ask":
      return status === "waiting" ? "The rules stop here. You decide." : "A person had to decide.";
    case "answered":
      return "A person answered.";
    case "stamp":
      return beat.result === "approved" ? "Approved and written to the ledger." : "Rejected.";
    default:
      return "";
  }
}
