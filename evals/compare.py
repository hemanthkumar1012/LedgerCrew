"""One agent against the team, on 60 invoices, with a real Gemini model.

    python -m evals.compare --limit 6        # a small try first
    python -m evals.compare                  # everything; stop and start again at any time

"one agent" gets the same model, the same read-only tools and the same instructions about what to
check, and decides alone. "team" is LedgerCrew. Two baselines without AI can be added, see
evals/rules_only.py; they need no key:

    python -m evals.compare --systems rules,rules-upper

Results are added one by one to evals/runs/<name>, so nothing is lost when a free quota runs out:
run the same command again later. A run only goes on with the same dataset, prompts, code, model and
settings. Otherwise it stops and says what changed.

A check that crashes or takes too long is "failed" or "timeout". It is never counted as a decision,
because sending a bad invoice to a person by accident is not the same as finding the problem.
"""

import argparse
import asyncio
import contextlib
import json
import os
import re
import tempfile
import time
from pathlib import Path

from langchain.agents import create_agent
from langchain.agents.middleware import ModelCallLimitMiddleware
from langchain.agents.structured_output import ToolStrategy
from langchain_core.callbacks import get_usage_metadata_callback
from langchain_core.messages import HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import BaseModel, Field
from sqlalchemy import select

from ledgercrew import agents, config, db, graph, schemas
from ledgercrew.agents import UNTRUSTED, Trace
from ledgercrew.graph import build_graph
from ledgercrew.models import MissingKey, make_model
from ledgercrew.money import to_paise
from ledgercrew.seed import BUYER, LINES, reset, seed
from ledgercrew.tools import Toolbox

from . import metrics
from .invoices import dataset
from .rules_only import RulesModel, true_fields
from .runs import Incompatible, Run, fingerprint

SEED = 7
ONE_AGENT_CALLS = 16  # model calls that the single agent may use for one invoice
# Words from the provider's own error messages. A bare 429 or 503 could be an amount.
OUTSIDE = re.compile(
    r"RESOURCE_EXHAUSTED|UNAVAILABLE|PERMISSION_DENIED|API_KEY_INVALID|API key not valid"
    r"|exceeded your current quota|RateLimitError"
)
BUSY = re.compile(r"RESOURCE_EXHAUSTED|UNAVAILABLE|RateLimitError")  # may pass after a while
WAITS = (30, 65, 65, 180)  # seconds; a limit per minute is over after 65


class QuotaReached(Exception):
    pass


class AgentFailed(Exception):
    """An agent did not finish. LedgerCrew then asks a person, but it found nothing itself."""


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


async def one_agent(model, toolbox, sample) -> dict:
    trace = Trace()
    tools = {t.name: t for a in ("matcher", "risk") for t in toolbox.for_agent(a)}
    agent = create_agent(
        model, tools=list(tools.values()), system_prompt=ONE_AGENT,
        response_format=ToolStrategy(Verdict),
        middleware=[ModelCallLimitMiddleware(run_limit=ONE_AGENT_CALLS, exit_behavior="error")],
    )
    result = await agent.ainvoke(
        {"messages": [HumanMessage(f"<invoice>\n{sample.text}\n</invoice>")]},
        {"callbacks": [trace]})
    verdict = result["structured_response"]
    return {"approved": verdict.approve, "found": verdict.problems, "right_reason": None,
            **trace.summary()}


async def team(model, toolbox, sample) -> dict:
    began = time.perf_counter()
    workflow = build_graph(model, toolbox, InMemorySaver())
    result = await workflow.ainvoke(
        {"case_id": "x", "document": sample.text, "our_gstin": BUYER, "steps": []},
        {"configurable": {"thread_id": "x"}, "recursion_limit": 40})
    for name, error in result.get("failed", {}).items():
        if OUTSIDE.search(error):
            raise QuotaReached(f"{name}: {error}")
        raise AgentFailed(f"{name}: {error}")
    found = [f["code"] for f in result["findings"]]
    return {
        "approved": "__interrupt__" not in result, "found": found,
        "right_reason": sample.must_find in found if sample.must_find else None,
        **{k: sum(s.get(k, 0) for s in result["steps"])
           for k in ("calls", "tokens_in", "tokens_out")},
        # Agents run at the same time, so their times cannot be added.
        "ms": round((time.perf_counter() - began) * 1000),
    }


async def rules(model, toolbox, sample) -> dict:
    return {**await team(RulesModel(), toolbox, sample), "calls": 0}


async def rules_upper(model, toolbox, sample) -> dict:
    return {**await team(true_fields(sample), toolbox, sample), "calls": 0}


SYSTEMS = {"one agent": one_agent, "team": team}
BASELINES = {"rules": rules, "rules-upper": rules_upper}


class TooSlow(Exception):
    pass


class BudgetReached(Exception):
    pass


async def patiently(system, model, toolbox, sample, timeout: float | None = None):
    """Try again later when the model is overloaded or a limit per minute is reached.

    The time limit is for one try. Waiting for the provider does not count.
    """
    for wait in (*WAITS, None):
        clock = asyncio.timeout(timeout)
        try:
            async with clock:
                return await system(model, toolbox, sample)
        except Exception as problem:
            if clock.expired():
                raise TooSlow from None
            if wait is None or not BUSY.search(str(problem)):
                raise
        print(f"Busy, or too many calls in a minute. Waiting {wait} s.", flush=True)
        await asyncio.sleep(wait)


async def which_limit(model) -> str:
    """Agent errors are cut short, so ask once more and read the whole message."""
    try:
        await model.ainvoke("Say ok.")
    except Exception as problem:
        found = re.findall(r"'(?:quotaId|quotaValue|retryDelay)': '[^']+'", str(problem))
        return ", ".join(found) or str(problem)[:1500]
    return "a single call works again, so it was a limit per minute"


@contextlib.contextmanager
def setting(name: str, value: str):
    """Change an environment variable for a moment."""
    before = os.environ.get(name)
    os.environ[name] = value
    try:
        yield
    finally:
        if before is None:
            del os.environ[name]
        else:
            os.environ[name] = before


def everything(engine) -> dict:
    """All rows of all tables, to be sure that nothing is left from the invoice before."""
    with engine.connect() as conn:
        return {t.name: sorted(map(repr, conn.execute(select(t))))
                for t in db.metadata.sorted_tables}


@contextlib.asynccontextmanager
async def own_records(folder: str, name: str):
    """A new database file and new MCP servers, used by one system only."""
    with setting("DATABASE_URL", f"sqlite:///{folder}/{name.replace(' ', '-')}.db"):
        seed()
        engine = db.connect()
        toolbox = Toolbox()
        await toolbox.__aenter__()
    try:
        yield engine, toolbox
    finally:
        engine.dispose()
        await toolbox.__aexit__(None, None, None)


def wrong_fields(engine, sample) -> list[str]:
    """What the ledger stored for an approved invoice, compared with the document."""
    with engine.connect() as conn:
        query = select(db.invoices).where(db.invoices.c.case_id == "x")
        row = conn.execute(query).mappings().first()
        billed = {(r["po_number"], r["line_no"]): r["billed"]
                  for r in conn.execute(select(db.po_lines)).mappings()}
    if row is None:
        return ["nothing stored"]
    true = sample.invoice
    wanted = {
        "vendor_gstin": true["supplier_gstin"], "invoice_number": true["invoice_number"],
        "invoice_date": true["invoice_date"], "po_number": sample.match["po_number"],
        "total": to_paise(true["total"]),
    }
    quantities = {(x["po_number"], x["line_no"]): x["billed"] for x in LINES}
    for line, pair in zip(true["lines"], sample.match["line_matches"], strict=True):
        place = (sample.match["po_number"], pair["po_line"])
        quantities[place] = quantities.get(place, 0) + line["quantity"]
    return [k for k, v in wanted.items() if row[k] != v] + ["quantities"] * (billed != quantities)


async def measure(model, samples, done: set, save, pause: float = 0, *, systems=None,
                  trial: int = 1, timeout: float | None = None, may_go_on=lambda: None) -> None:
    """Check every sample with every system. `may_go_on` returns a reason to stop, or None."""
    systems = systems or SYSTEMS
    todo = [(s, n) for s in samples for n in systems if (n, s.name) not in done]
    if not todo:
        return
    stopped = budget = None
    async with contextlib.AsyncExitStack() as stack:
        folder = stack.enter_context(tempfile.TemporaryDirectory())
        records = {}
        for name in {n: None for _, n in todo}:
            records[name] = await stack.enter_async_context(own_records(folder, name))
        clean = {name: everything(engine) for name, (engine, _) in records.items()}
        for sample, name in todo:
            if budget := may_go_on():
                break
            engine, toolbox = records[name]
            reset(engine)
            if everything(engine) != clean[name]:
                raise RuntimeError(f"{name} did not start {sample.name} with clean records")
            row = {"system": name, "invoice": sample.name, "kind": sample.kind, "trial": trial,
                   "status": "completed", "approved": None, "found": [], "right_reason": None,
                   "wrong_fields": None, "error": None, "calls": 0, "tokens_in": 0,
                   "tokens_out": 0, "ms": 0}
            with get_usage_metadata_callback() as used:
                try:
                    row |= await patiently(systems[name], model, toolbox, sample, timeout)
                except TooSlow:
                    row |= {"status": "timeout", "error": f"more than {timeout:g} s"}
                except Exception as problem:
                    if isinstance(problem, QuotaReached) or OUTSIDE.search(str(problem)):
                        stopped = str(problem)  # not a result, so nothing is saved
                        break
                    text = f"{type(problem).__name__}: {problem}"[:300]
                    row |= {"status": "failed", "error": text}
            if row["approved"] and name != "one agent":  # one agent has no step that stores
                row["wrong_fields"] = wrong_fields(engine, sample)
            save(row | {"model_versions": sorted(used.usage_metadata)})
            await asyncio.sleep(pause)
    # Raised here, because closing the MCP servers can swallow an error from inside.
    if stopped:
        raise QuotaReached(f"{stopped[:200]}\nLimit: {await which_limit(model)}")
    if budget:
        raise BudgetReached(budget)


def summary(rows: list[dict]) -> str:
    """The short table of older result files. New runs use metrics.report.

    Old files have no status. A crash of one agent has an error; a crash inside the team was not
    marked at all, so it cannot be told apart here.
    """
    rows = [r for r in rows if r.get("status", "completed") == "completed" and not r["error"]]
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


def prompts() -> dict:
    shapes = (schemas.Invoice, schemas.MatchReport, schemas.RiskReport, schemas.Plan, Verdict)
    return {
        "one agent": ONE_AGENT, "reader": agents.READER, "matcher": agents.MATCHER,
        "risk": agents.RISK, "supervisor": agents.SUPERVISOR,
        "first tasks": json.dumps(graph.FIRST_TASK),
        "answer formats": json.dumps([s.model_json_schema() for s in shapes], sort_keys=True),
    }


def settings(timeout: float | None) -> dict:
    return {
        "auto_approve_limit_paise": config.auto_approve_limit(), "agent_runs": graph.MAX_RUNS,
        "one_agent_calls": ONE_AGENT_CALLS, "timeout_s": timeout,
        "model_timeout_s": 60, "model_retries": 3,  # as in ledgercrew/models.py
    }


def show_old(file: Path) -> None:
    rows = [json.loads(x) for x in file.read_text(encoding="utf-8").splitlines() if x]
    print("Old format: prompts, code and dataset are not recorded, so it cannot be continued.\n")
    print(summary(rows))


def positive(text: str) -> int:
    if int(text) < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return int(text)


def main() -> None:
    every = SYSTEMS | BASELINES
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, help="only this many invoices, mixed kinds")
    parser.add_argument("--pause", type=float, default=0, help="seconds between two checks")
    parser.add_argument("--systems", default="one-agent,team",
                        help="any of one-agent, team, rules, rules-upper")
    parser.add_argument("--run", help="name of the run (default: the model's name)")
    parser.add_argument("--trials", type=positive, default=1, help="check every invoice this often")
    parser.add_argument("--timeout", type=float, default=300, help="seconds for one check")
    parser.add_argument("--retry-failed", action="store_true", help="try failed checks once more")
    parser.add_argument("--max-calls", type=positive, help="stop after this many model calls")
    parser.add_argument("--max-tokens", type=positive, help="stop after this many tokens")
    parser.add_argument("--price-in", type=float, help="dollars for a million input tokens")
    parser.add_argument("--price-out", type=float, help="dollars for a million output tokens")
    parser.add_argument("--dry-run", action="store_true", help="show the plan, call nothing")
    parser.add_argument("--show-old", type=Path, metavar="FILE", help="print an old result file")
    args = parser.parse_args()
    if args.show_old:
        return show_old(args.show_old)
    names = [n.strip().replace("one-agent", "one agent") for n in args.systems.split(",")]
    if unknown := [n for n in names if n not in every]:
        parser.error(f"unknown system: {', '.join(unknown)}")
    if (args.price_in is None) != (args.price_out is None):
        parser.error("give both --price-in and --price-out, or none")
    price = None if args.price_in is None else (args.price_in, args.price_out)

    needs_model = any(n in SYSTEMS for n in names)
    if needs_model and config.scripted():
        raise SystemExit("This needs a real model. Set MODEL=gemini.")
    everyone = dataset(SEED)
    samples = everyone
    if args.limit:
        samples = samples[:: max(1, len(samples) // args.limit)][: args.limit]
    model_name = config.gemini_model() if needs_model else "none"
    wanted = fingerprint(everyone, SEED, model_name, prompts(), settings(args.timeout))
    run = Run(args.run or (model_name if needs_model else "rules"))
    if args.dry_run:
        print(json.dumps(wanted, indent=2))
        print(f"\n{len(samples)} invoices, {args.trials} trial(s), systems: {', '.join(names)}"
              f"\nWould write to {run.folder}. Nothing was called or written.")
        return None

    model = None
    if needs_model:
        try:
            model = make_model()
        except MissingKey as error:
            raise SystemExit(f"{error}. Add it to .env first.") from None
    try:
        run.open(wanted, names, [s.name for s in samples], args.trials)
    except Incompatible as error:
        raise SystemExit(
            f"The run '{run.folder.name}' was made with something else:\n{error}\n\n"
            "Mixing them would make the numbers meaningless. Use --run with a new name.") from None

    spent = {"calls": 0, "tokens": 0}

    def save(row):
        run.add(row)
        spent["calls"] += row["calls"]
        spent["tokens"] += row["tokens_in"] + row["tokens_out"]
        result = {True: "approved", False: "to a person", None: row["status"]}[row["approved"]]
        print(f"{row['system']:<11} {row['invoice']:<22} {result}", flush=True)

    def may_go_on():
        if args.max_calls and spent["calls"] >= args.max_calls:
            return f"{spent['calls']} model calls used"
        if args.max_tokens and spent["tokens"] >= args.max_tokens:
            return f"{spent['tokens']} tokens used"
        return None

    began = time.time()
    try:
        for trial in range(1, args.trials + 1):
            asyncio.run(measure(
                model, samples, run.done(trial, args.retry_failed), save, args.pause,
                systems={n: every[n] for n in names}, trial=trial, timeout=args.timeout,
                may_go_on=may_go_on))
    except (QuotaReached, BudgetReached) as error:
        run.stopped(str(error))
        print(f"\nStopped: {error}\nRun the same command again later to go on.")
    result = metrics.compare(run.rows, run.manifest["planned"], price)
    text = metrics.report(result, run.manifest)
    (run.folder / "report.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    (run.folder / "report.md").write_text(text + "\n", encoding="utf-8")
    print(f"\n{text}\n\n{time.time() - began:.0f} s, saved in {run.folder}")
    return None


if __name__ == "__main__":
    main()
