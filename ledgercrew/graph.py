"""The workflow.

    supervisor <-> reader, then matcher and risk at the same time
        |
      decide --> record            (nothing wrong)
        |
      review (a person) --> record --> remember, or back to the matcher with a correction
"""

import operator
from datetime import UTC, datetime
from typing import Annotated, Literal, TypedDict

from langchain_core.language_models import BaseChatModel
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from . import agents, checks, config
from .money import rupees, to_paise
from .tools import Toolbox

# Raise this when saved steps of the old workflow cannot be continued by the new one.
WORKFLOW = 1
MAX_RUNS = 2  # how often one agent may run on a case
CORRECTABLE = {"po_number"}

REPORT = {"reader": "invoice", "matcher": "match", "risk": "risk"}  # where each answer is kept

FIRST_TASK = {
    "reader": "Read this invoice.",
    "matcher": "Find the purchase order and match every line.",
    "risk": "Look for signs of a mistake or fraud.",
}


def merge(old: dict, new: dict) -> dict:
    """Two agents can write at the same time. None removes a key."""
    return {k: v for k, v in {**(old or {}), **new}.items() if v is not None}


class Case(TypedDict, total=False):
    case_id: str
    document: str
    our_gstin: str
    asks: dict  # agent name -> what the supervisor wants from it
    invoice: dict | None
    match: dict | None
    risk: dict | None
    failed: Annotated[dict, merge]  # agent name -> error
    runs: Annotated[dict, merge]  # agent name -> number of runs
    findings: list[dict]
    quantities: list[dict]
    notes: list[dict]  # what people decided about this vendor before
    refused: str | None
    answer: dict | None
    outcome: dict | None
    steps: Annotated[list[dict], operator.add]


def step(who: str, text: str, **extra) -> list[dict]:
    now = datetime.now(UTC).isoformat(timespec="milliseconds")
    return [{"who": who, "text": text, "at": now, **extra}]


def to_run(case: Case) -> list[str]:
    """Agents that must still run. Code decides this, so no model can skip a check."""
    runs = case.get("runs", {})
    names = ["reader"] if case.get("invoice") is None else ["matcher", "risk"]
    return [n for n in names if case.get(REPORT[n]) is None and runs.get(n, 0) < MAX_RUNS]


def to_ask_again(case: Case) -> list[str]:
    """Agents that are not sure and may answer one more question."""
    return [
        name for name in ("matcher", "risk")
        if (case.get(REPORT[name]) or {"sure": True})["sure"] is False
        and case["runs"][name] < MAX_RUNS
    ]


def build_graph(model: BaseChatModel, toolbox: Toolbox, checkpointer):
    async def supervisor(case: Case) -> Command[Literal["reader", "matcher", "risk", "decide"]]:
        waiting = to_run(case)
        if waiting:  # nothing to choose, so no model call. Several agents run at the same time.
            return Command(goto=waiting, update={
                "asks": {name: FIRST_TASK[name] for name in waiting},
                "steps": step("supervisor", f"next: {', '.join(waiting)}"),
            })
        unsure = to_ask_again(case)
        if not unsure:
            return Command(goto="decide", update={"steps": step("supervisor", "next: decide")})

        trace = agents.Trace()
        try:
            progress = {k: case.get(k) for k in ("invoice", "match", "risk")}
            plan = await agents.plan_questions(model, unsure, progress, trace)
            asks = {q["agent"]: q["question"] for q in plan["questions"] if q["agent"] in unsure}
            reason = plan["reason"]
        except Exception as error:
            asks, reason = {}, f"could not plan ({type(error).__name__})"
        text = "; ".join(f"asks {name}: {question}" for name, question in asks.items()) or reason
        return Command(goto=list(asks) or ["decide"], update={
            "asks": asks,
            "steps": step("supervisor", f"next: {', '.join(asks) or 'decide'}")
            + step("question", text, **trace.summary()),
        })

    def failure(case: Case, name: str, error: Exception, trace) -> dict:
        text = f"{type(error).__name__}: {error}"[:300]
        return {
            "runs": {name: case.get("runs", {}).get(name, 0) + 1},
            "failed": {name: text},
            "steps": step(name, f"failed: {text}", **trace.summary()),
        }

    def success(case: Case, name: str, report: dict, text: str, trace, **extra) -> dict:
        return {
            "runs": {name: case.get("runs", {}).get(name, 0) + 1},
            "failed": {name: None},
            REPORT[name]: report,
            "steps": step(name, text, **trace.summary(), **extra),
        }

    async def reader(case: Case) -> dict:
        trace = agents.Trace()
        try:
            invoice = await agents.read_invoice(
                model, case["document"], case["asks"]["reader"], trace
            )
        except Exception as error:
            return failure(case, "reader", error, trace)
        return success(case, "reader", invoice, f"read invoice {invoice['invoice_number']}", trace)

    def worker(name: str):
        async def run(case: Case) -> dict:
            given = dict(case["invoice"])
            if name == "risk":
                given["full_text"] = case["document"]
            if case.get(REPORT[name]):
                given["your_last_report"] = case[REPORT[name]]
            trace = agents.Trace()
            try:
                report, used = await agents.run_agent(
                    name, model, toolbox, case["asks"][name], given, trace
                )
            except Exception as error:
                return failure(case, name, error, trace)
            return success(case, name, report, report["reason"], trace, tools=used)
        return run

    async def decide(case: Case) -> Command[Literal["record", "review"]]:
        invoice, match, risk = case.get("invoice"), case.get("match"), case.get("risk")
        found = [
            checks.finding("agent_failed", f"The {name} agent did not finish ({error})")
            for name, error in case.get("failed", {}).items()
        ]
        quantities = []
        if invoice:
            found += checks.check_reading(invoice, case["document"])
            found += checks.check_amounts(invoice)
            gstin = invoice["supplier_gstin"] or ""
            vendor = (await toolbox.call("get_vendor", gstin=gstin))["vendor"]
            past = (await toolbox.call("past_invoices", vendor_gstin=gstin))["invoices"]
            found += checks.check_vendor(invoice, vendor, past, case["case_id"], case["our_gstin"])
            if invoice["invoice_number"] and not any(f["code"] == "duplicate" for f in found):
                # past_invoices shows only recent ones; this looks at all of them.
                old = await toolbox.call(
                    "invoice_already_approved", vendor_gstin=gstin,
                    invoice_number=invoice["invoice_number"], case_id=case["case_id"],
                )
                if old["approved"]:
                    found.append(checks.finding("duplicate", "This invoice number is already "
                                                             "approved"))
            if invoice["total"] and to_paise(invoice["total"]) > config.auto_approve_limit():
                found.append(checks.finding(
                    "large_amount", f"{rupees(to_paise(invoice['total']))} is above the limit "
                                    f"of {rupees(config.auto_approve_limit())}"
                ))
        if match:
            order = None
            if match["po_number"]:
                order = (await toolbox.call(
                    "get_purchase_order", po_number=match["po_number"]
                ))["order"]
            differences, quantities = checks.check_order(invoice, match, order)
            found += differences
            if not match["sure"]:
                found.append(checks.finding("unsure", f"Matcher is not sure: {match['reason']}"))
        if risk:
            found += [
                checks.finding("concern", f"{c['what']}: “{c['evidence']}”", c["evidence"])
                for c in risk["concerns"]
            ]
            if not risk["sure"]:
                found.append(checks.finding("unsure", f"Risk agent is not sure: {risk['reason']}"))
        # Both reports are needed for an automatic approval, whatever happened above.
        if not (invoice and match and risk) and not found:
            found.append(checks.finding("incomplete", "The checks are not complete"))
        notes = []
        if found and invoice and invoice["supplier_gstin"]:
            try:
                notes = (await toolbox.call(
                    "recall_notes", vendor_gstin=invoice["supplier_gstin"],
                    about=" ".join(f["message"] for f in found),
                ))["notes"]
            except Exception:
                pass  # helpful for the person, but not needed to decide
        problems = "1 problem" if len(found) == 1 else f"{len(found)} problems"
        text = f"found {problems}, a person must decide" if found else "all checks passed"
        return Command(goto="review" if found else "record", update={
            "findings": found, "notes": notes, "quantities": quantities, "answer": None,
            "refused": None,
            "steps": step("rules", text),
        })

    def review(case: Case) -> Command[Literal["record", "matcher", "review"]]:
        # LangGraph runs this from the top again after the pause, so nothing is saved before it.
        invoice = case.get("invoice") or {}
        answer = interrupt({
            "case_id": case["case_id"],
            "supplier": invoice.get("supplier_name"),
            "invoice_number": invoice.get("invoice_number"),
            "total": rupees(to_paise(invoice["total"])) if invoice.get("total") else None,
            "findings": case["findings"],
            "notes": case.get("notes", []),
            "refused": case.get("refused"),
        })
        action, note = answer.get("action"), answer.get("note", "")
        who = answer.get("reviewer") or "person"
        if action == "correct" and invoice:
            fields = {k: v for k, v in answer.get("fields", {}).items() if k in CORRECTABLE}
            if fields:
                return Command(goto="matcher", update={
                    "asks": {"matcher": f"A person says the right purchase order is "
                                        f"{fields['po_number']}. Match the lines to it."},
                    "match": None,
                    "runs": {"matcher": 0},
                    "refused": None,
                    "steps": step("person", f"{who}: the order is {fields['po_number']}. {note}"),
                })
        can_save = all(invoice.get(f) for f in ("invoice_number", "invoice_date",
                                                "supplier_gstin", "total"))
        if action == "reject" or (action == "approve" and can_save):
            return Command(goto="record", update={
                "answer": {"action": action, "note": note, "reviewer": answer.get("reviewer", "")},
                "steps": step("person", f"{who}: {action}. {note}"),
            })
        return Command(goto="review", update={
            "refused": "Answer with approve, reject or a corrected po_number. An invoice with "
                       "missing details cannot be approved.",
        })

    async def record(case: Case) -> Command[Literal["review", "remember", "__end__"]]:
        invoice, answer = case.get("invoice") or {}, case.get("answer")
        status = "rejected" if answer and answer["action"] == "reject" else "approved"
        result = await toolbox.call(
            "record_decision",
            case_id=case["case_id"],
            status=status,
            decided_by="person" if answer else "rules",
            vendor_gstin=invoice.get("supplier_gstin") or "",
            invoice_number=invoice.get("invoice_number") or "",
            invoice_date=invoice.get("invoice_date") or "",
            total_paise=to_paise(invoice.get("total") or 0),
            po_number=(case.get("match") or {}).get("po_number"),
            quantities=case.get("quantities") or [],
            note=answer["note"] if answer else "",
            reviewer=answer["reviewer"] if answer else "",
        )
        if not result["saved"]:
            return Command(goto="review", update={
                "refused": result["reason"],
                "steps": step("ledger", f"refused: {result['reason']}"),
            })
        learn = answer and answer["note"].strip() and invoice.get("supplier_gstin")
        return Command(goto="remember" if learn else END, update={
            "outcome": {"status": status, "decided_by": "person" if answer else "rules"},
            "steps": step("ledger", f"saved as {status}"),
        })

    async def remember(case: Case) -> dict:
        """Keep the person's reason, so agents and people can find it next time."""
        problems = "; ".join(f["message"] for f in case["findings"])
        try:
            await toolbox.call(
                "save_note", case_id=case["case_id"],
                vendor_gstin=case["invoice"]["supplier_gstin"],
                text=f"{case['outcome']['status'].capitalize()}. Problem: {problems}. "
                     f"Reason given: {case['answer']['note']}",
            )
        except Exception as error:  # the decision is already saved
            return {"steps": step("memory", f"note not saved ({type(error).__name__})")}
        return {"steps": step("memory", "reason saved for next time")}

    graph = StateGraph(Case)
    graph.add_node("supervisor", supervisor)
    graph.add_node("reader", reader)
    graph.add_node("matcher", worker("matcher"))
    graph.add_node("risk", worker("risk"))
    graph.add_node("decide", decide)
    graph.add_node("review", review)
    graph.add_node("record", record)
    graph.add_node("remember", remember)
    graph.add_edge("remember", END)
    graph.add_edge(START, "supervisor")
    for name in ("reader", "matcher", "risk"):
        graph.add_edge(name, "supervisor")
    return graph.compile(checkpointer=checkpointer)
