# LedgerCrew

[![tests](https://github.com/hemanthkumar1012/LedgerCrew/actions/workflows/tests.yml/badge.svg)](https://github.com/hemanthkumar1012/LedgerCrew/actions/workflows/tests.yml)

A team of AI agents that checks supplier invoices before they are paid. It approves the clean ones and sends the rest to a person, with the reasons in plain words. Built with LangGraph, LangChain and MCP.

**[Live demo](https://ledgercrew.vercel.app)** (sample invoices and a scripted model, not an AI; the free server may need a minute to wake up)

![An invoice with a changed bank account, marked in red](docs/review.png)

**Status: parts 1 to 4 of 5.** The agents, vendor memory, queue and website work. Everything was tested with a scripted stand-in for the model. **It has not been run with a real Gemini key yet**, so there are no accuracy numbers here.

```
             supervisor
           /     |      \
      reader  matcher   risk
                 |        |
             MCP servers: procurement, vendors, ledger, memory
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
- **Agents cannot write.** Two tools change data, `record_decision` and `save_note`. No agent is given them; only the last steps call them.
- **Failing is safe.** If an agent crashes twice, or says it is not sure, a person decides.
- **The database has the last word.** Saving checks the remaining quantity again in the same transaction, and a unique index stops one invoice number from being approved twice, even by a person.
- **Money is whole paise**, never a float, when it is added or compared.
- **Memory holds people's reasons, not invoice text.** When a reviewer decides, the reason is saved with a vector (pgvector). Agents and reviewers see it on the next invoice from that supplier. It is background only: the same problem still needs a person.
- **A killed worker loses nothing.** Each step is saved before the next one starts. A worker holds a case with a lease that it keeps renewing; when it dies, another one continues from the last step. A test kills a real Celery worker to check this.
- **An answer belongs to one question.** If two people click at once, the first counts. If a job runs again after a crash, an old answer is not used for a new question.

## Run it

**Quick try** (Python 3.11+ and Node 20.19+, no database or key needed):

```bash
pip install -e .
cd web && npm install && npm run build && cd ..
ledgercrew serve --demo --offline
```

Open http://localhost:8000.

**Full setup** with PostgreSQL, Redis and a Celery worker:

```bash
docker compose up --build
```

**With Gemini:** copy `.env.example` to `.env`, add your key, and leave out `--offline`. For Docker, also set `MODEL=gemini`.

`--offline` uses the scripted model in `ledgercrew/offline.py`. It is not an AI: it reads the sample format with regular expressions, and its memory matches shared words instead of meaning.

**Command line only:**

```bash
ledgercrew seed
ledgercrew check samples/04_bank_changed.txt --offline
ledgercrew review <case id> reject --note "supplier did not confirm" --offline
```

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

```bash
pip install -e ".[dev]"
pytest
```

The workflow tests use the real graph and real MCP servers; only the model is scripted. GitHub runs them on SQLite and on PostgreSQL, with a real Redis and Celery worker, and also starts the Docker setup and sends an invoice through it. To run the PostgreSQL and queue tests yourself, set `TEST_DATABASE_URL` (its tables are deleted) and `TEST_REDIS_URL` (it is emptied).

## Hosting

The live demo runs on free plans: the website on Vercel, the backend as one Docker container on Render. `web/vercel.json` sends the website's `/api` calls to Render.

This small version has no Redis and no PostgreSQL. The backend checks one invoice at a time and keeps its data in SQLite, which is lost when the server restarts or sleeps. Uploads are off, because every visitor sees every case. The full version is the Docker setup above.

## Known limits

- Reads text files and PDFs that contain text. Scans and photos are refused.
- The website asks the server for news every second instead of keeping a connection open.
- Reviewer keys are simple shared secrets, not accounts.
- The GST check uses the first two digits of the GSTINs. Special cases such as SEZ units go to a person.
- GSTINs are checked for format and check character, not looked up on the GST portal.
- Whole-number quantities only.

## Next

Part 5: a measured comparison with a real model.

## Contributors

Built by [V. Hemanth Kumar](https://github.com/hemanthkumar1012) with [Claude](https://github.com/claude) as AI pair programmer.
