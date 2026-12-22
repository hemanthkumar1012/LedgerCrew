# Upgrade progress

## Phase 1: prove the value of the architecture

**Code: done and tested offline. Real model: pending.** The new format has not been run with Gemini yet, so the phase is not verified until that run is finished.

### What was there, and what changed

| Wanted | Before | Now |
|---|---|---|
| One agent against the team | existing, `evals/compare.py` | kept, same prompts and tools |
| Rules-only baseline | missing | `evals/rules_only.py`, raw text and true fields are separate systems |
| Safe going on after a stop | wrong: only the model name was compared | `evals/runs.py`, a manifest with hashes; other experiments are refused |
| Failed and slow checks | wrong: counted as "to a person" | own status, left out of every share |
| Clean start for each check | partial: records were reset, both systems shared a database | own database and MCP servers for each system, checked before every invoice |
| Wrong stored fields | only in `evals/stress.py` | also in the comparison, read from the ledger |
| Recall for each problem | missing | `evals/metrics.py`, also counts stops for the wrong reason |
| Coverage, p50/p95, cost, intervals | missing | `evals/metrics.py`; a cost without a price is "unknown" |
| Trials, budget, time limit, dry run | missing | options of `evals/compare.py`; one trial and no budget by default |
| Old result files | - | `python -m evals.compare --show-old FILE`; they cannot be continued |

Nothing in `ledgercrew/`, the website, the API or the database was changed.

### Bugs that were fixed

Each was first shown by a failing test on commit 2ea6aab.

1. A crash was saved as "to a person", so crashing on a bad invoice looked like catching it. For the team, the row did not even say that an agent had crashed.
2. Any error text with "429", "503" or "quota" in it, such as an amount of 503.00, stopped the whole run as if the provider were down.
3. Results were continued by model name only, so different prompts or code could be mixed.
4. The comparison left `DATABASE_URL` pointing to its deleted temporary database.

### How to finish it (needs a key, uses quota)

From the results so far, both systems together need about 8 model calls for one invoice.

```bash
python -m evals.compare --dry-run --limit 6
python -m evals.compare --run phase1-b --limit 6 --max-calls 80 --pause 10
python -m evals.compare --run phase1-b --max-calls 600 --pause 10
```

Or use **Actions > compare with Gemini**. Prefer a fixed run name and finish it before changing code or prompts. GitHub installs the newest allowed packages, so a new release in between can also make a run refuse to go on.

### Rollout and rollback

Only evaluation code, tests, docs and the manual workflow changed. Rollback is reverting the commit. Runs are kept in `evals/runs/`, which Git and Docker ignore; published results are copied to `evals/baselines/` by hand.

### Limits

- The invoices are generated from two templates. Real ones vary much more, so the results do not carry over directly.
- The fixed parser was written for one of these two layouts. Its result says how a parser fails on an unknown layout, not how good parsers can be.
- "Right reason" for a problem means that its code is among the findings. An unreadable invoice also reports `unknown_vendor`, so that row flatters the parser.
- One agent explains itself in free text and stores nothing, so its reasons and stored fields are not measured.
- Tokens of tries that ended in a provider error are not counted.
- Two processes must not write to the same run at the same time.

## Phase 2: durable execution and review

**Code: done and tested.** It was started before the real-model run of Phase 1 was finished, on the owner's request.

### What was there, and what changed

| Wanted | Before | Now |
|---|---|---|
| A change and its message together | wrong: saved first, then sent; a message lost in between waited for a worker restart | `ledgercrew/outbox.py`, written in the same transaction, sent afterwards, sent again when lost |
| Jobs that kill their worker | wrong: started again for ever | counted in the database, stopped after `MAX_ATTEMPTS`, started again by a person |
| Who did what, and when | only the last reviewer was stored | `ledgercrew/history.py`, sealed entries in the transaction of the change |
| New versions of the workflow | missing | `WORKFLOW` in `graph.py`; an open case of another version starts again on its own thread |
| Older databases | new tables only | new columns are added at the start; older code can still read and write |
| Numbers for operation | missing | `/api/system` and the System page |

Stable operation IDs, leases, one decision per case and answers tied to one question existed already and were kept.

### Where a crash can happen

| Crash | What happens next |
|---|---|
| before the case is saved | nothing was saved, the visitor sees an error |
| after saving, before sending | the outbox sends it |
| after sending, before it is marked as sent | it is sent twice, one worker takes it |
| while a worker checks | the lease ends, another worker goes on from the last saved step |
| after the decision is saved in the ledger, before the case is finished | the step runs again and finds the same decision |

### Failures shown before the change

On commit 9da58b8, a case that killed its worker was taken 50 times out of 50, and an invoice added while the queue was down was never sent when it came back. Both are now tests in `tests/test_durability.py`, one with a Redis that really starts late.

### Rollout and rollback

Existing routes, answers and commands are unchanged. New: `GET /api/cases/{id}/history`, `GET /api/system`, `MAX_ATTEMPTS`, `HISTORY_KEY`. The first start adds two tables and three columns and deletes nothing. Rollback is reverting the commit; the new columns have defaults, so the old code runs with them. Changes made by the old code are missing in the history.

### Limits

- The outbox is sent by the website process. While that is down, nothing new is sent; the messages stay saved.
- The attempt limit is tested by letting leases run out, and a killed worker by killing a real one. A model run that crashes the process itself was not produced.
- Without `HISTORY_KEY` the seals catch mistakes, not an attacker. Changing the key makes older histories look changed.
- Existing cases have no history from before the update.

## Later phases

Not started. What exists already, for planning:

| Phase | Existing | Missing |
|---|---|---|
| 3. Document intelligence | text and text PDFs (`documents.py`), marks beside the source text (`web/src/CaseView.jsx`), partial deliveries through received and billed quantities (`checks.py`) | OCR, page and box positions, confidence, separate corrections, more layouts |
| 4. Anomaly detection and operations | time, calls and tokens for each agent (`agents.py`) | history features, Isolation Forest, batch processing, replay |
