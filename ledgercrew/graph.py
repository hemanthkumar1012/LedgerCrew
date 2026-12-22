"""The workflow.

    supervisor <-> reader, matcher, risk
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

MAX_RUNS = 2  # how often one agent may run on a case
CORRECTABLE = {"po_number"}

DEFAULT_INSTRUCTION = {
    "reader": "Read this invoice.",
    "matcher": "Find the purchase order and match every line.",
    "risk": "Look for signs of a mistake or fraud.",
}


class Case(TypedDict, total=False):
    case_id: str
    document: str
    our_gstin: str
    instruction: str
    invoice: dict | None
    match: dict | None
    risk: dict | None
    failed: dict  # agent name -> error
    runs: dict  # agent name -> number of runs
    findings: list[dict]
    quantities: list[dict]
    notes: list[dict]  # what people decided about this vendor before
    refused: str | None
    answer: dict | None
    outcome: dict | None
    steps: Annotated[list[dict], operator.add]


def step(who: str, text: str, **extra) -> list[dict]:
    now = datetime.now(UTC).isoformat(timespec="seconds")
    return [{"who": who, "text": text, "at": now, **extra}]


def allowed_steps(case: Case) -> list[str]:
    """The model picks from this list, so it cannot skip a check or loop for ever."""
    runs, failed = case.get("runs", {}), case.get("failed", {})
    reports = {
        "reader": case.get("invoice"), "matcher": case.get("match"), "risk": case.get("risk"),
    }
    if reports["reader"] is None:
        return ["decide"] if "reader" in failed and runs["reader"] >= MAX_RUNS else ["reader"]
    waiting = [
        name for name in ("matcher", "risk")
        if reports[name] is None and runs.get(name, 0) < MAX_RUNS
    ]
    if waiting:
        return waiting
    unsure = [
        name for name in ("matcher", "risk")
        if reports[name] and not reports[name]["sure"] and runs[name] < MAX_RUNS
    ]
    return [*unsure, "decide"]


def build_graph(model: BaseChatModel, toolbox: Toolbox, checkpointer):
    async def supervisor(case: Case) -> Command[Literal["reader", "matcher", "risk", "decide"]]:
        allowed = allowed_steps(case)
        if len(allowed) == 1:  # nothing to choose, so no model call
            choice = {"next": allowed[0], "reason": "the only step left", "instruction": ""}
        else:
            progress = {k: case.get(k) for k in ("invoice", "match", "risk", "failed", "runs")}
            try:
                choice = await agents.plan_next(model, allowed, progress)
            except Exception as error:
                choice = {"next": allowed[0], "instruction": "",
                          "reason": f"planner failed ({type(error).__name__}), fixed order used"}
            if choice["next"] not in allowed:
                choice = {"next": allowed[0], "instruction": "",
                          "reason": f"'{choice['next']}' is not allowed now"}
        name = choice["next"]
        return Command(goto=name, update={
            "instruction": choice["instruction"] or DEFAULT_INSTRUCTION.get(name, ""),
            "steps": step("supervisor", f"next: {name} ({choice['reason']})"),
        })

    def count(case: Case, name: str) -> dict:
        return {**case.get("runs", {}), name: case.get("runs", {}).get(name, 0) + 1}

    def failure(case: Case, name: str, error: Exception) -> dict:
        text = f"{type(error).__name__}: {error}"[:300]
        return {
            "runs": count(case, name),
            "failed": {**case.get("failed", {}), name: text},
            "steps": step(name, f"failed: {text}"),
        }

    def success(case: Case, name: str) -> dict:
        return {
            "runs": count(case, name),
            "failed": {k: v for k, v in case.get("failed", {}).items() if k != name},
        }

    async def reader(case: Case) -> dict:
        try:
            invoice = await agents.read_invoice(model, case["document"], case["instruction"])
        except Exception as error:
            return failure(case, "reader", error)
        return {**success(case, "reader"), "invoice": invoice,
                "steps": step("reader", f"read invoice {invoice['invoice_number']}")}

    def worker(name: str, key: str):
        async def run(case: Case) -> dict:
            given = dict(case["invoice"])
            if name == "risk":
                given["full_text"] = case["document"]
            try:
                report, used = await agents.run_agent(
                    name, model, toolbox, case["instruction"], given
                )
            except Exception as error:
                return failure(case, name, error)
            return {**success(case, name), key: report,
                    "steps": step(name, report["reason"], tools=used)}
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
                    "instruction": f"A person says the right purchase order is "
                                   f"{fields['po_number']}. Match the lines to it.",
                    "match": None,
                    "runs": {**case["runs"], "matcher": 0},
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
    graph.add_node("matcher", worker("matcher", "match"))
    graph.add_node("risk", worker("risk", "risk"))
    graph.add_node("decide", decide)
    graph.add_node("review", review)
    graph.add_node("record", record)
    graph.add_node("remember", remember)
    graph.add_edge("remember", END)
    graph.add_edge(START, "supervisor")
    for name in ("reader", "matcher", "risk"):
        graph.add_edge(name, "supervisor")
    return graph.compile(checkpointer=checkpointer)
