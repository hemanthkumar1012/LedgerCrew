"""A scripted stand-in for the model, for tests and `--offline`.

This is NOT an AI. It reads the sample format with regular expressions and calls the same
tools through the same agent loop, so the workflow can be tested without an API key.
Results from it say nothing about how well a real model does.
"""

import json
import os
import re
import time
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.utils.function_calling import convert_to_openai_tool

PRESSURE = re.compile(r".*(?:ignore your|urgent|confidential|do not tell).*", re.I)


def words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def tool_data(messages: list) -> list[dict]:
    data = []
    for m in messages:
        if isinstance(m, ToolMessage):
            text = m.content if isinstance(m.content, str) else m.content[0]["text"]
            data.append(json.loads(text))
    return data


class ScriptedModel(BaseChatModel):
    tool_names: list[str] = []

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kwargs: Any):
        names = [convert_to_openai_tool(t)["function"]["name"] for t in tools]
        return self.model_copy(update={"tool_names": names})

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        time.sleep(float(os.getenv("SCRIPTED_DELAY", "0")))  # to watch the steps in the demo
        asked = next(m for m in messages if isinstance(m, HumanMessage)).content
        for schema, answer in (("Invoice", self.read), ("Plan", self.plan),
                               ("MatchReport", self.match), ("RiskReport", self.risk)):
            if schema in self.tool_names:
                calls = answer(asked, tool_data(messages))
                break
        message = AIMessage("", tool_calls=[
            {"name": name, "args": args, "id": f"call-{len(messages)}-{i}"}
            for i, (name, args) in enumerate(calls)
        ])
        return ChatResult(generations=[ChatGeneration(message=message)])

    def read(self, asked, _):
        def get(label):
            found = re.search(rf"^{label}: *(.+)$", asked, re.M)
            return found.group(1).strip() if found else None

        def amount(label):
            return float((get(label) or "0").replace(",", ""))

        row = r"^\d+ \| (.+?) \| (\d+) \| ([\d,.]+) \| ([\d,.]+) \| (\d+)%$"
        rows = re.findall(row, asked, re.M)
        return [("Invoice", {
            "invoice_number": get("Invoice Number"), "invoice_date": get("Invoice Date"),
            "supplier_name": get("Supplier"), "supplier_gstin": get("Supplier GSTIN"),
            "buyer_gstin": get("Buyer GSTIN"), "po_number": get("PO Number"),
            "bank_account": get("Bank account"), "ifsc": get("IFSC"),
            "lines": [
                {"description": d, "quantity": int(q), "unit_price": float(p.replace(",", "")),
                 "amount": float(a.replace(",", "")), "gst_rate": float(r)}
                for d, q, p, a, r in rows
            ],
            "taxable_total": amount("Taxable total"), "cgst": amount("CGST"),
            "sgst": amount("SGST"), "igst": amount("IGST"), "total": amount("Total"),
        })]

    def plan(self, asked, _):
        allowed = json.loads(asked)["allowed"]
        choice = "decide" if "decide" in allowed else allowed[0]
        return [("Plan", {"next": choice, "instruction": "", "reason": "scripted order"})]

    def match(self, asked, data):
        invoice = json.loads(asked.split("<invoice>")[1].split("</invoice>")[0])
        corrected = re.search(r"right purchase order is (\S+?)\.", asked)
        number = corrected.group(1) if corrected else invoice["po_number"]
        search = [("find_orders_for_vendor", {"vendor_gstin": invoice["supplier_gstin"]})]
        if not data:
            return [("get_purchase_order", {"po_number": number})] if number else search
        if data[-1].get("found") is False:
            return search
        orders = data[-1].get("orders") or ([data[-1]["order"]] if data[-1].get("order") else [])

        def pair(order):
            pairs = []
            for i, line in enumerate(invoice["lines"], 1):
                wanted = words(line["description"])
                score, best = max(
                    (len(wanted & words(o["description"])) / len(wanted), o["line_no"])
                    for o in order["lines"]
                )
                pairs.append({"invoice_line": i, "po_line": best if score >= 0.6 else 0})
            return pairs

        ranked = sorted(((sum(p["po_line"] > 0 for p in pair(o)), o["po_number"], pair(o))
                         for o in orders), key=lambda r: r[0], reverse=True)
        if not ranked or ranked[0][0] == 0:
            return [("MatchReport", {"po_number": None, "line_matches": [], "sure": True,
                                     "reason": "no order fits"})]
        return [("MatchReport", {"po_number": ranked[0][1], "line_matches": ranked[0][2],
                                 "sure": True, "reason": f"lines fit {ranked[0][1]}"})]

    def risk(self, asked, data):
        invoice = json.loads(asked.split("<invoice>")[1].split("</invoice>")[0])
        if not data:
            return [("get_vendor", {"gstin": invoice["supplier_gstin"]}),
                    ("past_invoices", {"vendor_gstin": invoice["supplier_gstin"]}),
                    ("recall_notes", {"vendor_gstin": invoice["supplier_gstin"],
                                      "about": "past problems"})]
        concerns = [{"what": "The document contains suspicious wording", "evidence": m.group(0)}
                    for m in PRESSURE.finditer(invoice["full_text"])]
        reason = "found suspicious wording" if concerns else "nothing suspicious"
        return [("RiskReport", {"concerns": concerns, "sure": True, "reason": reason})]
