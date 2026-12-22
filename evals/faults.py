"""A model that is right, except for one planned mistake.

It returns the known right answer and then damages it. This is a test tool, not an AI.
"""

import copy

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.utils.function_calling import convert_to_openai_tool

from ledgercrew.money import NUMBER
from ledgercrew.seed import BUYER, LINES, ORDERS

from .invoices import VENDOR, add_up

IDS = ("invoice_number", "supplier_gstin", "buyer_gstin", "bank_account", "ifsc")
AMOUNTS = ("taxable_total", "cgst", "sgst", "igst", "total")


# Reader mistakes
def wrong_digit(rng, s, i, m, r):
    """One digit of an amount is misread."""
    target, key = rng.choice(
        [(i, k) for k in AMOUNTS if i[k]]
        + [(x, k) for x in i["lines"] for k in ("quantity", "unit_price", "amount")])
    old = str(target[key])
    places = [n for n, c in enumerate(old) if c.isdigit()]
    n = rng.choice(places)
    new = old[:n] + rng.choice([d for d in "0123456789" if d != old[n]]) + old[n + 1:]
    target[key] = type(target[key])(float(new))


def wrong_number(rng, s, i, m, r):
    """A different number from the same page is used."""
    target, key = rng.choice(
        [(i, k) for k in AMOUNTS if i[k]]
        + [(x, k) for x in i["lines"] for k in ("quantity", "unit_price", "amount")])
    others = [n for n in (float(t.replace(",", "")) for t in NUMBER.findall(s.text))
              if n != target[key] and 0 < n < 10**7]
    target[key] = type(target[key])(rng.choice(others))


def wrong_id(rng, s, i, m, r):
    """One character of a number such as the GSTIN or bank account is misread."""
    key = rng.choice(IDS)
    n = rng.randrange(len(i[key]))
    i[key] = i[key][:n] + rng.choice("3578BSEZ".replace(i[key][n], "")) + i[key][n + 1:]


def lost_value(rng, s, i, m, r):
    """A value or a whole line is left out."""
    key = rng.choice([*IDS, "taxable_total", "total", "po_number", "lines"])
    if key == "lines":
        n = rng.randrange(len(i["lines"]))
        del i["lines"][n]
        m["line_matches"] = [
            {"invoice_line": x["invoice_line"] - (x["invoice_line"] > n + 1),
             "po_line": x["po_line"]}
            for x in m["line_matches"] if x["invoice_line"] != n + 1]
    else:
        i[key] = None


def tidied_up(rng, s, i, m, r):
    """The reader 'corrects' the invoice to what it should say. This hides the problem."""
    vendor = VENDOR.get(i["supplier_gstin"]) or next(
        v for v in VENDOR.values() if i["supplier_name"].startswith(v["name"]))
    i.update(supplier_gstin=vendor["gstin"], bank_account=vendor["bank_account"],
             ifsc=vendor["ifsc"], buyer_gstin=BUYER)
    if s.kind == "duplicate":
        i["invoice_number"] = "KC/26/110"
    keep = []
    for x, pair in zip(i["lines"], m["line_matches"], strict=True):
        row = next((o for o in LINES if o["po_number"] == m["po_number"]
                    and o["line_no"] == pair["po_line"]), None)
        if row:
            x.update(unit_price=row["unit_price"] / 100, gst_rate=float(row["gst_rate"]),
                     quantity=min(x["quantity"], row["received"] - row["billed"]))
            keep.append((x, pair))
    i["lines"] = [x for x, _ in keep]
    m["line_matches"] = [{"invoice_line": n, "po_line": p["po_line"]}
                         for n, (_, p) in enumerate(keep, 1)]
    add_up(i, vendor["gstin"][:2] == "37")


# Matcher mistakes
def wrong_line(rng, s, i, m, r):
    """A line is matched to another product on the same order."""
    pair = rng.choice(m["line_matches"])
    others = [x["line_no"] for x in LINES
              if x["po_number"] == m["po_number"] and x["line_no"] != pair["po_line"]]
    pair["po_line"] = rng.choice(others or [9])


def wrong_order(rng, s, i, m, r):
    """The invoice is matched to another order, of the same supplier if there is one."""
    others = [o["po_number"] for o in ORDERS if o["po_number"] != m["po_number"]]
    same = [o["po_number"] for o in ORDERS if o["po_number"] in others
            and o["vendor_gstin"] == i["supplier_gstin"]]
    m["po_number"] = rng.choice(same or others)
    for pair in m["line_matches"]:
        pair["po_line"] = rng.choice(
            [x["line_no"] for x in LINES if x["po_number"] == m["po_number"]])


def invented_order(rng, s, i, m, r):
    m["po_number"] = f"PO-{rng.randint(2000, 9999)}"


# Risk mistakes
def saw_nothing(rng, s, i, m, r):
    r.clear()


FAULTS = {f.__name__: f for f in (
    wrong_digit, wrong_number, wrong_id, lost_value, tidied_up, wrong_line, wrong_order,
    invented_order, saw_nothing)}


class FaultyModel(BaseChatModel):
    answers: dict = {}
    tool_names: list[str] = []

    @classmethod
    def plan(cls, sample, fault, rng):
        i, m, r = (copy.deepcopy(x) for x in (sample.invoice, sample.match, sample.concerns))
        before = copy.deepcopy((i, m, r))
        if fault:
            FAULTS[fault](rng, sample, i, m, r)
        changed = (i, m, r) != before
        return cls(answers={
            "Invoice": i, "MatchReport": m,
            "RiskReport": {"concerns": r, "sure": True, "reason": "looked at everything"},
        }), changed

    @property
    def _llm_type(self) -> str:
        return "faulty"

    def bind_tools(self, tools, **kwargs):
        names = [convert_to_openai_tool(t)["function"]["name"] for t in tools]
        return self.model_copy(update={"tool_names": names})

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        name = next(n for n in self.answers if n in self.tool_names)
        call = {"name": name, "args": self.answers[name], "id": "1"}
        return ChatResult(generations=[ChatGeneration(message=AIMessage("", tool_calls=[call]))])

