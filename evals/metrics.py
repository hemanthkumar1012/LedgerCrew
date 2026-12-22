"""Turns result rows into numbers. A check that did not finish is never counted as a decision."""

import math

from .runs import latest

NAMES = {
    "one agent": "one agent", "team": "team", "rules": "rules only",
    "rules-upper": "rules with true fields*",
}


def percentile(values: list[float], p: float) -> float | None:
    """Nearest rank: the result is always a value that was really measured."""
    if not values:
        return None
    return sorted(values)[max(0, math.ceil(p / 100 * len(values)) - 1)]


def interval(hits: int, n: int) -> tuple[float, float] | None:
    """95% Wilson interval. With few invoices, even 0 mistakes leaves a lot of doubt."""
    if n == 0:
        return None
    z = 1.96
    middle = (hits + z * z / 2) / (n + z * z)
    half = z / (n + z * z) * math.sqrt(hits * (n - hits) / n + z * z / 4)
    return max(0.0, middle - half), min(1.0, middle + half)


def share(hits: int, n: int) -> dict:
    return {"hits": hits, "of": n, "interval": interval(hits, n)}


def measure_system(rows: list[dict], price: tuple[float, float] | None) -> dict:
    """`rows` are finished checks of one system."""
    bad = [r for r in rows if r["kind"] != "clean"]
    good = [r for r in rows if r["kind"] == "clean"]
    approved = [r for r in rows if r["approved"]]
    stored = [r for r in approved if r["wrong_fields"] is not None]
    tokens_in, tokens_out = (sum(r[k] for r in rows) for k in ("tokens_in", "tokens_out"))
    if tokens_in + tokens_out == 0 and not any(r["calls"] for r in rows):
        cost = 0.0  # no model was used
    elif price is None:
        cost = None  # unknown, which is not the same as free
    else:
        cost = (tokens_in * price[0] + tokens_out * price[1]) / 1_000_000
    n = len(rows)
    defects = {}
    for kind in sorted({r["kind"] for r in bad}):
        mine = [r for r in bad if r["kind"] == kind]
        stopped = [r for r in mine if not r["approved"]]
        # One agent explains itself in free text, so its reason cannot be checked by code.
        known = [r for r in mine if r["right_reason"] is not None]
        defects[kind] = {
            "stopped": share(len(stopped), len(mine)),
            "right_reason": share(sum(r["right_reason"] for r in known), len(known))
            if known else None,
        }
    return {
        "finished": n,
        "wrong_approvals": share(sum(r["approved"] for r in bad), len(bad)),
        "wrong_fields": share(sum(bool(r["wrong_fields"]) for r in stored), len(stored))
        if stored or not approved else None,
        "clean_approvals": share(sum(r["approved"] for r in good), len(good)),
        "to_a_person": share(n - len(approved), n),
        "defects": defects,
        "calls": sum(r["calls"] for r in rows) / n if n else None,
        "tokens": (tokens_in + tokens_out) / n if n else None,
        "cost": cost / n if n and cost is not None else None,
        "p50_ms": percentile([r["ms"] for r in rows], 50),
        "p95_ms": percentile([r["ms"] for r in rows], 95),
    }


def compare(rows: list[dict], planned: dict, price=None) -> dict:
    rows = latest(rows)
    systems = planned["systems"]
    cases = [(i, t) for t in range(1, planned["trials"] + 1) for i in planned["invoices"]]
    finished = {
        s: {(r["invoice"], r["trial"]): r for r in rows
            if r["system"] == s and r["status"] == "completed"} for s in systems
    }
    both = [c for c in cases if all(c in finished[s] for s in systems)]
    coverage = {}
    for s in systems:
        status = [r["status"] for r in rows
                  if r["system"] == s and (r["invoice"], r["trial"]) in cases]
        coverage[s] = {"planned": len(cases), "completed": status.count("completed"),
                       "failed": status.count("failed"), "timeout": status.count("timeout"),
                       "not_run": len(cases) - len(status)}
    return {
        "paired": len(both),
        "coverage": coverage,
        "systems": {s: measure_system([finished[s][c] for c in both], price) for s in systems},
        "disagreements": [
            {"invoice": c[0], "trial": c[1], "kind": finished[systems[0]][c]["kind"],
             "approved": {s: finished[s][c]["approved"] for s in systems}}
            for c in both if len({finished[s][c]["approved"] for s in systems}) > 1
        ],
        "model_versions": sorted({v for r in rows for v in r.get("model_versions", [])}),
    }


def text_of(value: dict | None) -> str:
    if value is None:
        return "not stored"
    if value["of"] == 0:
        return "no cases"
    low, high = value["interval"]
    return f"{value['hits']} of {value['of']} ({low:.0%} to {high:.0%})"


def number(value, form: str) -> str:
    return "unknown" if value is None else format(value, form)


def table(head: list[str], rows: list[list[str]]) -> list[str]:
    return [f"| {' | '.join(r)} |" for r in (head, ["---"] * len(head), *rows)]


def report(result: dict, manifest: dict) -> str:
    systems = result["systems"]
    made_by = manifest["fingerprint"]
    lines = [
        f"{result['paired']} invoices finished by {'both' if len(systems) == 2 else 'all'}.", "",
        f"Model {made_by['model']}, dataset {made_by['dataset']['hash']} "
        f"(seed {made_by['dataset']['seed']}), code {made_by['code']}, "
        f"commit {manifest['revision']}.", "",
    ]
    def row(label, field, show):
        return [label, *(show(m[field]) for m in systems.values())]
    lines += table(["", *(NAMES.get(s, s) for s in systems)], [
        row("Bad invoices approved", "wrong_approvals", text_of),
        row("Approved with a wrong stored field", "wrong_fields", text_of),
        row("Clean invoices approved", "clean_approvals", text_of),
        row("Sent to a person", "to_a_person", text_of),
        row("Model calls", "calls", lambda v: number(v, ".1f")),
        row("Tokens", "tokens", lambda v: number(v, ",.0f")),
        row("Cost in dollars", "cost", lambda v: number(v, ".5f")),
        row("Seconds, half are faster (p50)", "p50_ms",
            lambda v: number(v and v / 1000, ".2f")),
        row("Seconds, 95% are faster (p95)", "p95_ms",
            lambda v: number(v and v / 1000, ".2f")),
    ])
    lines += ["", "Only invoices that every system finished are compared above. Percentages in "
              "brackets are 95% intervals. Calls, tokens and cost are averages for one invoice."]
    if "rules-upper" in systems:
        lines += ["", "\\* Gets the true fields instead of the document. It shows the limit of "
                  "the rules and is not a fair rival to the systems that read the invoice."]

    lines += ["", "Did every check finish?", ""] + table(
        ["", "Planned", "Finished", "Failed", "Too slow", "Not run"],
        [[NAMES.get(s, s), *(str(v) for v in c.values())] for s, c in result["coverage"].items()])
    kinds = sorted({k for m in systems.values() for k in m["defects"]})
    if kinds:
        def cell(system, kind):
            d = system["defects"].get(kind)
            if d is None:
                return "no cases"
            why = d["right_reason"]
            text = f"{d['stopped']['hits']} of {d['stopped']['of']}"
            return text if why is None else f"{text}, right reason {why['hits']}"
        lines += ["", "Bad invoices that were stopped:", ""] + table(
            ["Problem", *(NAMES.get(s, s) for s in systems)],
            [[k, *(cell(m, k) for m in systems.values())] for k in kinds])
    if result["disagreements"]:
        lines += ["", "Where they disagree:", ""] + table(
            ["Invoice", *(NAMES.get(s, s) for s in systems)],
            [[f"{d['invoice']}, trial {d['trial']}",
              *("approved" if a else "to a person" for a in d["approved"].values())]
             for d in result["disagreements"]])
    if len(result["model_versions"]) > 1:
        lines += ["", f"Warning: the provider answered with more than one model version: "
                  f"{', '.join(result['model_versions'])}."]
    return "\n".join(lines)
