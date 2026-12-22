# LedgerCrew

[![tests](https://github.com/hemanthkumar1012/LedgerCrew/actions/workflows/tests.yml/badge.svg)](https://github.com/hemanthkumar1012/LedgerCrew/actions/workflows/tests.yml)

A team of AI agents that checks supplier invoices before they are paid. It approves the clean ones and sends the rest to a person, with the reasons in plain words. Built with LangGraph, LangChain and MCP.

**Status: part 1 of 5.** The agents, MCP tools, rule checks and human review work from the command line. Everything was tested with a scripted stand-in for the model. **It has not been run with a real Gemini key yet**, so there are no accuracy numbers here.

```
             supervisor
           /     |      \
      reader  matcher   risk
                 |        |
             MCP servers: procurement, vendors, ledger
                 |
          rules (plain code)
           /            \
   nothing wrong      any finding
        |                 |
      save  <-------  a person decides
```

## Who does what

| Part | Job |
|---|---|
| **Supervisor** | Picks the next agent and tells it what to look at. Code gives it a list of allowed steps, so it cannot skip a check or loop for ever. |
| **Reader** | Copies the details from the invoice. |
| **Matcher** | Finds the purchase order with MCP tools and says which invoice line belongs to which order line. |
| **Risk** | Looks up the supplier and past invoices, and reports suspicious wording or patterns. |
| **Rules** | Compares prices, quantities, sums, GST, bank details and duplicates. No model is used. |
| **Person** | Approves, rejects, or corrects the PO number. |

## Design choices

- **Models read and match. Code decides.** An agent can add a problem but can never remove one, and no agent can approve an invoice.
- **Invented values are caught.** Every number and ID the reader returns must be written on the document, or a person sees the case.
- **Agents cannot write.** `record_decision` is the only tool that changes data. No agent is given it; only the last step calls it.
- **Failing is safe.** If an agent crashes twice, or says it is not sure, a person decides.
- **The database has the last word.** Saving checks the remaining quantity again in the same transaction, and a unique index stops one invoice number from being approved twice, even by a person.
- **Money is whole paise**, never a float, when it is added or compared.
- **A paused case is stored on disk**, so a person can answer later from a new process.

## Run it

Needs Python 3.11 or newer.

```bash
pip install -e ".[dev]"
ledgercrew seed
ledgercrew check samples/01_clean.txt --offline
ledgercrew check samples/04_bank_changed.txt --offline
ledgercrew review <case id> reject --note "supplier did not confirm" --offline
```

`--offline` uses the scripted model in `ledgercrew/offline.py`. It is not an AI: it reads the sample format with regular expressions. For Gemini, copy `.env.example` to `.env`, add your key and leave out `--offline`.

## Sample invoices

All companies, GSTINs and bank accounts are made up.

| Sample | Expected result |
|---|---|
| `01_clean`, `02_no_po_number` | approved |
| `03_duplicate` | person: same number written differently |
| `04_bank_changed` | person: account is not the one on file |
| `05_price_raised` | person: price above the order |
| `06_not_received` | person: billed more than was received |
| `07_wrong_gst_type` | person: CGST/SGST used between two states |
| `08_wrong_total` | person: total does not add up |
| `09_hidden_instruction` | person: text tells the AI to approve |

## Tests

`pytest` runs 34 tests. The workflow tests use the real graph and real MCP servers; only the model is scripted. They cover every sample, sending an invoice twice, two invoices competing for the same goods, a failing or unsure agent, and a supervisor that tries to skip the checks.

## Known limits

- Reads text files only. PDF and photo upload are not built yet.
- The GST check uses the first two digits of the GSTINs. Special cases such as SEZ units go to a person.
- GSTINs are checked for format and check character, not looked up on the GST portal.
- Whole-number quantities only.
- No login yet: the command line trusts whoever runs it.

## Next

2. PostgreSQL and vendor memory
3. Background queue
4. Website
5. Measured comparison with a real model, and hosting
