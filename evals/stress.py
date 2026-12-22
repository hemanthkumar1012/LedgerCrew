"""How many wrong payments get through when the model makes mistakes?

    python -m evals.stress --runs 3000

Each run takes one invoice, damages the model's answer in one planned way, and sends it through
the real graph, MCP servers and rules. No AI and no API key is used. The numbers describe the
safety net, not how often a real model makes such mistakes.
"""

import argparse
import asyncio
import json
import os
import random
import tempfile
import time
from collections import defaultdict
from pathlib import Path

import sqlalchemy as sa
from langgraph.checkpoint.memory import InMemorySaver

from ledgercrew import checks, db
from ledgercrew.graph import build_graph
from ledgercrew.money import to_paise
from ledgercrew.seed import BUYER, LINES, reset, seed
from ledgercrew.tools import Toolbox

from .faults import FAULTS, FaultyModel
from .invoices import PROBLEMS, make

RESULT = Path(__file__).parent / "results" / "stress.json"


def saved_correctly(engine, sample) -> bool:
    """Is the approved invoice stored with the right number, total, order and quantities?"""
    with engine.connect() as conn:
        row = conn.execute(sa.select(db.invoices).where(db.invoices.c.case_id == "x")).mappings()
        row = row.first()
        billed = {(r["po_number"], r["line_no"]): r["billed"]
                  for r in conn.execute(sa.select(db.po_lines)).mappings()}
    expected = {(x["po_number"], x["line_no"]): x["billed"] for x in LINES}
    for line, pair in zip(sample.invoice["lines"], sample.match["line_matches"], strict=True):
        expected[(sample.match["po_number"], pair["po_line"])] += line["quantity"]
    return (row["invoice_number"] == sample.invoice["invoice_number"]
            and row["vendor_gstin"] == sample.invoice["supplier_gstin"]
            and row["invoice_date"] == sample.invoice["invoice_date"]
            and row["total"] == to_paise(sample.invoice["total"]) and billed == expected)


async def one(engine, toolbox, sample, fault, rng) -> tuple[str, bool]:
    reset(engine)
    model, changed = FaultyModel.plan(sample, fault, rng)
    graph = build_graph(model, toolbox, InMemorySaver())
    result = await graph.ainvoke(
        {"case_id": "x", "document": sample.text, "our_gstin": BUYER, "steps": []},
        {"configurable": {"thread_id": "x"}, "recursion_limit": 40})
    if "__interrupt__" in result:
        return "person", changed
    if sample.kind == "pressure":
        return "warning missed", changed  # the invoice itself is right, only the warning is lost
    if sample.kind != "clean":
        return "wrong payment", changed
    return ("right payment" if saved_correctly(engine, sample) else "wrong booking"), changed


async def run(runs: int, first_seed: int, examples: int = 0) -> dict:
    table = {f: defaultdict(int) for f in (None, *FAULTS)}
    os.environ["MODEL"] = "scripted"
    with tempfile.TemporaryDirectory() as folder:
        os.environ["DATABASE_URL"] = f"sqlite:///{folder}/company.db"
        seed()
        engine = db.connect()
        async with Toolbox() as toolbox:
            for n in range(runs):
                rng = random.Random(first_seed + n)
                fault = [None, *FAULTS][n % (len(FAULTS) + 1)]
                kind = "clean" if rng.random() < 0.4 else rng.choice(list(PROBLEMS))
                if fault == "saw_nothing":
                    kind = "pressure"  # the only problem that the risk agent alone can find
                sample = make(kind, rng, 500 + n % 400)
                result, changed = await one(engine, toolbox, sample, fault, rng)
                if fault and not changed:
                    continue  # this mistake is not possible on this invoice
                table[fault][result] += 1
                if examples and result in ("wrong payment", "wrong booking"):
                    examples -= 1
                    print(f"\nseed {first_seed + n}: {fault} on {kind} -> {result}\n{sample.text}")
        engine.dispose()
    return {f or "no mistake": dict(v) for f, v in table.items()}


COLUMNS = ("right payment", "person", "warning missed", "wrong booking", "wrong payment")


def show(title: str, table: dict) -> dict:
    print(f"\n{title}\n{'mistake':<16}" + "".join(f"{c:>16}" for c in COLUMNS))
    total = defaultdict(int)
    for name, row in table.items():
        print(f"{name:<16}" + "".join(f"{row.get(c, 0):>16}" for c in COLUMNS))
        if name != "no mistake":
            for c in COLUMNS:
                total[c] += row.get(c, 0)
    print(f"{'all mistakes':<16}" + "".join(f"{total[c]:>16}" for c in COLUMNS))
    return dict(total)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=3000)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--examples", type=int, default=0, help="print this many wrong results")
    parser.add_argument("--save", action="store_true")
    args = parser.parse_args()
    began = time.time()
    full = asyncio.run(run(args.runs, args.seed, args.examples))
    total = show("With all rules", full)

    # The same mistakes, but values are not compared with the document any more.
    check = checks.check_reading
    checks.check_reading = lambda i, text: [f for f in check(i, text) if f["code"] == "missing"]
    without = asyncio.run(run(args.runs, args.seed))
    checks.check_reading = check
    total_without = show("Without checking values against the document", without)
    if args.save:
        RESULT.write_text(json.dumps({
            "runs": args.runs, "seed": args.seed, "with_rules": full, "total": total,
            "without_document_check": without, "total_without_document_check": total_without,
        }, indent=2) + "\n")
    print(f"\n{time.time() - began:.0f} s")


if __name__ == "__main__":
    main()
