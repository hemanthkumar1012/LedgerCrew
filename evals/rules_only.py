"""Two baselines without any AI. Both go through the same graph, MCP servers, rules and storage.

rules        Raw text, read by the fixed parser of the offline demo. It knows one layout. An invoice
             in another layout cannot be read, so it goes to a person.
rules-upper  The true fields and line matches are given. This shows the most the rules could do with
             perfect reading. It does not read a document, so it is not a fair rival to the others.

Neither looks for suspicious wording: judging text is the risk agent's job, not a rule.
"""

from ledgercrew.offline import ScriptedModel

from .faults import FaultyModel

NO_OPINION = {"concerns": [], "sure": True, "reason": "wording is not checked by rules"}


class RulesModel(ScriptedModel):
    """Stands where the model would be, but only parses text and compares words."""

    def match(self, asked, data):
        if '"supplier_gstin": null' in asked:
            return [("MatchReport", {"po_number": None, "line_matches": [], "sure": True,
                                     "reason": "the invoice could not be read"})]
        return super().match(asked, data)

    def risk(self, asked, data):
        return [("RiskReport", NO_OPINION)]


def true_fields(sample) -> FaultyModel:
    return FaultyModel(answers={
        "Invoice": sample.invoice, "MatchReport": sample.match, "RiskReport": NO_OPINION,
    })
