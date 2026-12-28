# LedgerCrew

[![tests](https://github.com/hemanthkumar1012/LedgerCrew/actions/workflows/tests.yml/badge.svg)](https://github.com/hemanthkumar1012/LedgerCrew/actions/workflows/tests.yml)

A team of AI agents that checks supplier invoices before they are paid. It approves the clean ones and sends the rest to a person, with the reasons in plain words. Built with LangGraph, LangChain and MCP.

**[Live demo](https://ledgercrew.vercel.app)** (sample invoices and a scripted model, not an AI; the free server may need a minute to wake up)

![A 3D desk: a magnifier reads the invoice, the purchase order slides in and is tied to its line, a red pencil marks the raised price, and the invoice is lifted up for a person to decide](docs/desk.gif)

The desk on the website shows the real steps of an invoice. The magnifier is the reader, the order sheet the matcher, the folder the risk agent, the red pencil the rules, and the stamp the final decision. Drag to turn the desk, change the view, or press a step to stay on it. The same invoice is always one click away as plain text.

**Status:** the agents, vendor memory, queue and website work. The automatic tests and the live demo use a scripted stand-in for the model. A first comparison with real Gemini covers 37 of 60 invoices, see [below](#one-agent-a-team-or-only-rules). Progress is in [docs/upgrade-progress.md](docs/upgrade-progress.md).

![The supervisor calls the reader first, then the matcher and risk agents at the same time. Plain-code rules then save clean invoices and send any problem to a person](docs/how-it-works.png)

## Sign in or explore

![LedgerCrew login and recruiter walkthrough](docs/login.png)

Choose **Recruiter demo** for a read-only, recorded invoice review. It loads from the web bundle even if the API is asleep.

The live deployment uses `PERSONAL_WORKSPACES=1`, `DEMO=0`, and `UPLOADS=1`. Registration creates an empty private workspace. The recruiter walkthrough uses only the browser recording. Personal mode ignores reviewer keys and disables sample and reset endpoints. A previous demo account can sign in with its password to start fresh if its account record still exists.

For durable personal workspaces, set `NEON_DATABASE_URL` on the API service to a dedicated direct PostgreSQL URL with TLS enabled. It takes precedence over `DATABASE_URL` in personal mode. Use an empty database with permission to create schemas and the vector extension. Never commit the URL. One API process runs the private queue. Accounts and sessions use the default schema. Each private workspace gets its own schema, and workflow checkpoints use workspace-specific thread IDs. New accepted PDF uploads are stored byte-for-byte in the workspace's invoice_pdfs table alongside extracted text and review records. Open Saved PDFs to view or download an original. This does not backfill earlier uploads. Text files retain extracted text only. The existing limits of 2 MB and 10 pages per PDF apply. Keep independent backups and monitor database storage and transfer usage.

Without this variable, local development can use file-backed SQLite. Switching storage does not import old records. To test restart recovery, point `TEST_PERSONAL_POSTGRES` at a disposable empty database and run `pytest tests/test_persistence.py`.

For a separately configured team server, leave personal mode off. Choose **Sign up** with your email and a password of 12–256 characters. In private mode, enter your administrator-issued reviewer key from `REVIEWERS`. Your team shares the workspace. Actions use the reviewer name associated with the key. Removing or rotating that key disables the linked account. API clients can still use `X-Reviewer-Key`.

With `DEMO=1`, registration is open and the sample API remains public. Use a dedicated demo database and fictional data only. Clearing samples leaves accounts intact. Demo accounts cannot authorize private requests.

Serve the website and API on the same HTTPS origin outside local development. Browser sessions expire after eight hours. Sign out to revoke the current session earlier. Login and signup share a per-process limit of 15 attempts per client IP per minute. Email verification and password recovery are not included.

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

## One agent, a team, or only rules?

`evals/compare.py` sends the same 60 generated invoices (24 clean, 36 with 12 kinds of problems, two layouts) through different systems.

**With a real model** (`gemini-3.5-flash-lite`, 22 Dec 2026). The free quota ended after 37 invoices, so this is a first look and not a proof:

| | Bad invoices approved | Clean invoices approved | Model calls | Tokens | Seconds |
|---|---|---|---|---|---|
| One agent with the same tools | 2 of 13 | 23 of 24 | 2.5 | 3,523 | 6.7 |
| LedgerCrew | 0 of 13 | 24 of 24 | 5.3 | 5,863 | 12.7 |

The single agent approved two invoices that were already paid once. The team costs about 1.7 times the tokens and takes twice as long. The 95% intervals for bad approvals still overlap (4% to 42%, and 0% to 23%). [Details and limits](evals/baselines/2026-12-22-gemini-3.5-flash-lite.md).

**Without any AI**, on all 60 invoices:

| | Bad invoices approved | Clean invoices approved |
|---|---|---|
| Rules, with a fixed parser for one layout | 3 of 36 | 7 of 24 |
| Rules, given the true fields | 3 of 36 | 24 of 24 |

The second row does not read documents. It shows the most the rules can do, and is not a rival to the systems above. Together they show what the model is for: reading layouts that nobody wrote a parser for, and noticing suspicious wording (the 3 bad invoices that rules approve). Everything else on this dataset is caught by plain code. [Details](evals/baselines/2026-12-23-rules.md).

```bash
python -m evals.compare --systems rules,rules-upper   # no key, about 15 seconds
python -m evals.compare --dry-run                     # shows the plan, calls nothing
python -m evals.compare --limit 6 --max-calls 80      # a small try with Gemini
python -m evals.compare --max-calls 600               # everything
```

- Run the same command again to go on after a quota. A run only goes on with the same dataset, prompts, code, model, packages and settings; after a change, give it a new `--run` name.
- A check that crashes or takes too long is listed on its own. It is never counted as a caught problem.
- Give `--price-in` and `--price-out` (dollars for a million tokens) to see the cost. Without them it says "unknown".
- Every check starts with clean records in its own temporary database. Your own database is not used.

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
- **An invoice and its queue message are saved together.** The message goes into an outbox table in the same transaction and is sent to Redis afterwards. If Redis is down, the invoice waits and is sent when Redis is back; nobody has to restart anything. A message may be sent twice, which is harmless, because only one worker can take a case.
- **An invoice that keeps crashing its workers is stopped.** The tries are counted in the database, where a crash cannot reset them. After 4 it is shown as stopped, and a person can start it again.
- **The history cannot be changed quietly.** Each entry is sealed (HMAC-SHA256) together with the one before it, in the same transaction as the change itself. The website says which entry no longer fits. Set `HISTORY_KEY`, or someone who can write to the database could compute new seals.
- **Open cases survive a new workflow.** Each case knows its workflow version. After an incompatible change the check starts again, and an old answer does not count for it.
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

The workflow tests use the real graph and real MCP servers; only the model is scripted. `cd web && npm test` checks the logic behind the 3D desk. GitHub runs them on SQLite and on PostgreSQL, with a real Redis and Celery worker, and also starts the Docker setup and sends an invoice through it. To run the PostgreSQL and queue tests yourself, set `TEST_DATABASE_URL` (its tables are deleted) and `TEST_REDIS_URL` (it is emptied).

## Hosting

The live demo runs on free plans: the website on Vercel, the backend as one Docker container on Render. `web/vercel.json` sends the website's `/api` calls to Render.

This small version has no Redis and no PostgreSQL. The backend checks one invoice at a time and keeps its data in SQLite, which is lost when the server restarts or sleeps. Uploads are off, because every visitor sees every case. The full version is the Docker setup above.

## Known limits

- Reads text files and PDFs that contain text. Scans and photos are refused.
- The website has a clear picture of queue, times and errors (System page), but nothing sends an alert.
- Seals show that a history was changed, not what it said before. Keep database backups.
- The website asks the server for news every second instead of keeping a connection open.
- Reviewer keys are simple shared secrets, not accounts.
- The GST check uses the first two digits of the GSTINs. Special cases such as SEZ units go to a person.
- GSTINs are checked for format and check character, not looked up on the GST portal.
- Whole-number quantities only.

## Next

Finish the comparison on all 60 invoices, with several trials. After that, see [docs/upgrade-progress.md](docs/upgrade-progress.md).

## Author

[V. Hemanth Kumar](https://github.com/hemanthkumar1012)
