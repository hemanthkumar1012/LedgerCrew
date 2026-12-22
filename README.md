# LedgerCrew

[![tests](https://github.com/hemanthkumar1012/LedgerCrew/actions/workflows/tests.yml/badge.svg)](https://github.com/hemanthkumar1012/LedgerCrew/actions/workflows/tests.yml)

A team of AI agents that checks supplier invoices before they are paid. It approves the clean ones and sends the rest to a person, with the reasons in plain words. Built with LangGraph, LangChain and MCP.

**[Live demo](https://ledgercrew.vercel.app)** (sample invoices and a scripted model, not an AI; the free server may need a minute to wake up)

![An invoice with a changed bank account, marked in red](docs/review.png)

**Status: parts 1 to 4 of 5.** The agents, vendor memory, queue and website work. Everything was tested with a scripted stand-in for the model. **It has not been run with a real Gemini key yet**, so there are no accuracy numbers here.

<<<<<<< Updated upstream
```
             supervisor ----> reader
              /      \
        matcher      risk          (at the same time)
              \      /
       MCP servers: procurement, vendors, ledger, memory
                 |
          rules (plain code)
           /            \
   nothing wrong      any finding
        |                 |
      save  <-------  a person decides
```
=======
![A supervisor calls the reader, matcher and risk agents. Plain-code rules then save clean invoices and send any problem to a person](docs/how-it-works.png)
>>>>>>> Stashed changes

## Who does what

| Part | Job |
|---|---|
| **Supervisor** | Sends out the agents. When one is not sure, a model asks it one specific question. Code decides which agents must run, so no check can be skipped or repeated for ever. |
| **Reader** | Copies the details from the invoice. |
| **Matcher** | Finds the purchase order with MCP tools and says which invoice line belongs to which order line. |
| **Risk** | Looks up the supplier and past invoices, and reports suspicious wording or patterns. |
| **Rules** | Compares prices, quantities, sums, GST, bank details and duplicates. No model is used. |
| **Person** | Approves, rejects, or corrects the PO number. |

## Stress test: what if the model is wrong?

Models make mistakes, so `evals/stress.py` makes them on purpose. Each run takes a generated invoice, damages the agent's answer in one way, and sends it through the real graph, MCP servers and rules. A wrong payment is a bad invoice that gets approved, or a good one stored with a wrong number, total, order or quantity.

| What the model does wrong | Runs | Wrong payments | Without the document check |
|---|---|---|---|
| Misreads one digit of an amount | 500 | 0 | 1 |
| Takes another number from the page | 500 | 0 | 0 |
| Misreads a GSTIN, bank account or invoice number | 500 | 0 | 46 |
| Leaves out a value or a line | 482 | 0 | 0 |
| “Corrects” the invoice and hides the problem | 272 | 0 | 272 |
| Matches a line to the wrong product | 500 | 0 | 0 |
| Picks the wrong purchase order | 500 | 0 | 0 |
| Makes up an order number | 500 | 0 | 0 |
| Misses a suspicious sentence | 500 | 0 | 0 |
| **All** | **4,254** | **0** | **319** |

The last column repeats the test without comparing the reader's values with the text on the document.

- **It found a real gap.** When the matcher put an overpriced keyboard on the order line of a ₹9,000 monitor, the price check saw nothing and the invoice was approved. Two rules were added: item names must share a word, and a price far below the agreed one needs a person. The table is from new random invoices.
- **One mistake still gets through.** If the risk agent misses a suspicious sentence, no rule notices. In those runs the invoice was right in every other way, so the money was right but the warning was lost.
- **No AI is used here.** The table shows what happens after a mistake, not how often a real model makes one. The mistakes are the kinds I thought of; a real model may find others.

```bash
python -m evals.stress --runs 5000 --seed 100000    # about 20 minutes, no key needed
```

## One agent or a team?

`evals/compare.py` runs 60 invoices (24 clean, 36 with 12 kinds of problems, two layouts) through a single agent with the same model and tools, and through LedgerCrew. It counts wrong approvals, model calls, tokens and seconds. It needs a Gemini key and **has not been run yet**, so there is no result here.

```bash
python -m evals.compare --limit 6    # a small try
python -m evals.compare              # everything; run it again if a free quota stops it
```

## Design choices

- **Models read and match. Code decides.** An agent can add a problem but can never remove one, and no agent can approve an invoice.
- **Invented values are caught.** Every number and ID the reader returns must be written on the document, or a person sees the case.
- **Agents cannot write.** Two tools change data, `record_decision` and `save_note`. No agent is given them; only the last steps call them.
- **Every step is traced.** Each agent run stores its time, model calls, tokens and tools, and the website shows them.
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

Part 5: run the comparison with a real model and put the result here, whatever it is.

## Author

[V. Hemanth Kumar](https://github.com/hemanthkumar1012)
