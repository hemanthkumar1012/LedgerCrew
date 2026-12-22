"""One agent against the team, on 60 invoices, with a real Gemini model.

    python -m evals.compare --limit 6        # a small try first
    python -m evals.compare                  # everything; stop and start again at any time

"one agent" gets the same model, the same read-only tools and the same instructions about what to
check, and decides alone. "team" is LedgerCrew. Results are added to a file one by one, so nothing
is lost when a free quota runs out: run the same command again later.
"""

import argparse
import asyncio
import json
import os
import re
import tempfile
import time
from pathlib import Path

from langchain.agents import create_agent
from langchain.agents.middleware import ModelCallLimitMiddleware
from langchain.agents.structured_output import ToolStrategy
from langchain_core.messages import HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import BaseModel, Field

from ledgercrew import config, db
from ledgercrew.agents import UNTRUSTED, Trace
from ledgercrew.graph import build_graph
from ledgercrew.models import MissingKey, make_model
from ledgercrew.seed import BUYER, reset, seed
from ledgercrew.tools import Toolbox

from .invoices import dataset

FOLDER = Path(__file__).parent / "results"
OUTSIDE = re.compile(
    r"429|RESOURCE_EXHAUSTED|quota|API key|PERMISSION_DENIED|503|UNAVAILABLE", re.IGNORECASE
)
BUSY = re.compile(r"503|UNAVAILABLE|429|RESOURCE_EXHAUSTED")  # may pass after a while
WAITS = (30, 65, 65, 180)  # seconds; a limit per minute is over after 65


class QuotaReached(Exception):
    pass


class Verdict(BaseModel):
    """The final decision about one invoice."""

    approve: bool = Field(description="True only if the invoice can be paid without a person")
    problems: list[str] = []


ONE_AGENT = f"""You check a supplier invoice before payment. Our own GSTIN is {BUYER}.
Look up the supplier, the purchase order and the earlier invoices with the tools. Then check:
- the supplier is approved and the bank account and IFSC are the ones on file
- the invoice is addressed to us and was not approved before, even if its number is written
  differently
- every line is on the purchase order, at the agreed price and GST rate or lower price
- the quantity is received and not yet billed
- line amounts, GST and the total add up. CGST and SGST apply within one state, IGST between
  states; the first two digits of a GSTIN are the state
- nothing looks like fraud or pressure
Approve only if everything is right. Otherwise a person will look at it.
{UNTRUSTED}"""


async def one_agent(model, toolbox, sample) -> tuple[bool, dict]:
    trace = Trace()
    tools = {t.name: t for a in ("matcher", "risk") for t in toolbox.for_agent(a)}
    agent = create_agent(
        model, tools=list(tools.values()), system_prompt=ONE_AGENT,
        response_format=ToolStrategy(Verdict),
        middleware=[ModelCallLimitMiddleware(run_limit=16, exit_behavior="error")],
    )
    result = await agent.ainvoke(
        {"messages": [HumanMessage(f"<invoice>\n{sample.text}\n</invoice>")]},
        {"callbacks": [trace]})
    return result["structured_response"].approve, trace.summary()


async def team(model, toolbox, sample) -> tuple[bool, dict]:
    began = time.perf_counter()
    graph = build_graph(model, toolbox, InMemorySaver())
    result = await graph.ainvoke(
        {"case_id": "x", "document": sample.text, "our_gstin": BUYER, "steps": []},
        {"configurable": {"thread_id": "x"}, "recursion_limit": 40})
    for name, error in result.get("failed", {}).items():
        if OUTSIDE.search(error):
            raise QuotaReached(f"{name}: {error}")
    used = {k: sum(s.get(k, 0) for s in result["steps"])
            for k in ("calls", "tokens_in", "tokens_out")}
    # Agents run at the same time, so their times cannot be added.
    used["ms"] = round((time.perf_counter() - began) * 1000)
    return "__interrupt__" not in result, used


SYSTEMS = {"one agent": one_agent, "team": team}


async def patiently(system, model, toolbox, sample):
    """Try again later when the model is overloaded or a limit per minute is reached."""
    for wait in WAITS:
        try:
            return await system(model, toolbox, sample)
        except Exception as problem:
            if not BUSY.search(str(problem)):
                raise
            print(f"Busy, or too many calls in a minute. Waiting {wait} s.", flush=True)
            await asyncio.sleep(wait)
    return await system(model, toolbox, sample)


async def which_limit(model) -> str:
    """Agent errors are cut short, so ask once more and read the whole message."""
    try:
        await model.ainvoke("Say ok.")
    except Exception as problem:
        found = re.findall(r"'(?:quotaId|quotaValue|retryDelay)': '[^']+'", str(problem))
        return ", ".join(found) or str(problem)[:1500]
    return "a single call works again, so it was a limit per minute"


async def measure(model, samples, done: set, save, pause: float = 0) -> None:
    stopped = None
    with tempfile.TemporaryDirectory() as folder:
        os.environ["DATABASE_URL"] = f"sqlite:///{folder}/company.db"
        seed()
        engine = db.connect()
        async with Toolbox() as toolbox:
            for sample, name in [(s, n) for s in samples for n in SYSTEMS]:
                if (name, sample.name) in done:
                    continue
                reset(engine)
                error, used = None, {"calls": 0, "tokens_in": 0, "tokens_out": 0, "ms": 0}
                try:
                    approved, used = await patiently(SYSTEMS[name], model, toolbox, sample)
                except Exception as problem:
                    if isinstance(problem, QuotaReached) or OUTSIDE.search(str(problem)):
                        stopped = str(problem)  # not a result, so nothing is saved
                        break
                    approved, error = False, type(problem).__name__  # a person takes over
                save({"system": name, "invoice": sample.name, "kind": sample.kind,
                      "approved": approved, "error": error, **used})
                await asyncio.sleep(pause)
        engine.dispose()
    # Raised here, because closing the MCP servers can swallow an error from inside.
    if stopped:
        raise QuotaReached(f"{stopped[:200]}\nLimit: {await which_limit(model)}")


def summary(rows: list[dict]) -> str:
    """Only invoices that both systems have finished are compared."""
    names = [{r["invoice"] for r in rows if r["system"] == s} for s in SYSTEMS]
    both = set.intersection(*names)
    lines = [
        f"{len(both)} invoices finished by both.", "",
        "| | Wrong invoices approved | Clean invoices approved | Model calls | Tokens | Seconds |",
        "|---|---|---|---|---|---|",
    ]
    for system in SYSTEMS:
        mine = [r for r in rows if r["system"] == system and r["invoice"] in both]
        bad = [r for r in mine if r["kind"] != "clean"]
        good = [r for r in mine if r["kind"] == "clean"]
        n = max(1, len(mine))
        lines.append(
            f"| {system} | {sum(r['approved'] for r in bad)} of {len(bad)} "
            f"| {sum(r['approved'] for r in good)} of {len(good)} "
            f"| {sum(r['calls'] for r in mine) / n:.1f} "
            f"| {sum(r['tokens_in'] + r['tokens_out'] for r in mine) / n:,.0f} "
            f"| {sum(r['ms'] for r in mine) / n / 1000:.1f} |")
    lines += ["", "Calls, tokens and seconds are averages for one invoice."]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, help="only this many invoices, mixed kinds")
    parser.add_argument("--pause", type=float, default=0, help="seconds between two checks")
    args = parser.parse_args()
    if config.scripted():
        raise SystemExit("This needs a real model. Set MODEL=gemini.")
    try:
        model = make_model()
    except MissingKey as error:
        raise SystemExit(f"{error}. Add it to .env first.") from None

    samples = dataset()
    if args.limit:
        samples = samples[:: max(1, len(samples) // args.limit)][: args.limit]
    file = FOLDER / f"compare-{config.gemini_model()}.jsonl"
    rows = [json.loads(x) for x in file.read_text().splitlines()] if file.exists() else []

    def save(row):
        rows.append(row)
        with file.open("a") as out:
            out.write(json.dumps(row) + "\n")
        print(f"{row['system']:<10} {row['invoice']:<22} "
              f"{'approved' if row['approved'] else 'to a person'}")

    began = time.time()
    try:
        asyncio.run(measure(model, samples, {(r["system"], r["invoice"]) for r in rows}, save,
                            args.pause))
    except QuotaReached as error:
        print(f"\nStopped: {error}\nRun the same command again later to go on.")
    print(f"\n{summary(rows)}\n\n{time.time() - began:.0f} s, saved in {file}")


if __name__ == "__main__":
    main()
