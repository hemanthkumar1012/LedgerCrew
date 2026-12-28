import asyncio
import contextlib
import hmac
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import quote

import sqlalchemy as sa
from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import auth, cases, config, db, documents, history, outbox, system
from .money import rupees
from .seed import fill, reset
from .storage import open_checkpointer
from .tools import SharedToolbox
from .work import Busy, process
from .workspaces import Workspaces

log = logging.getLogger("ledgercrew")
ROOT = Path(__file__).parent.parent


@asynccontextmanager
async def lifespan(app: FastAPI):
    if not config.personal() and not config.demo() and not config.reviewers():
        raise RuntimeError("Set REVIEWERS=name:key, or DEMO=1 for sample data that anyone may use")
    engine = app.state.engine = db.connect()
    app.state.jobs = set()
    app.state.free = asyncio.Semaphore(config.local_jobs())
    personal_pg = config.personal() and engine.dialect.name == "postgresql"
    if personal_pg:
        with engine.begin() as conn:
            conn.execute(sa.text("CREATE EXTENSION IF NOT EXISTS vector"))
    else:
        db.create_tables(engine)
    auth.metadata.create_all(engine)
    if config.demo():
        with engine.connect() as conn:
            empty = conn.execute(sa.select(db.vendors.c.gstin).limit(1)).first() is None
        if empty:
            fill(engine)
    app.state.workspaces = Workspaces(engine) if config.personal() else None
    if not config.personal() or personal_pg:
        async with open_checkpointer(setup=True):
            pass
    app.state.tools = None if config.personal() or config.redis_url() else SharedToolbox()
    app.state.wake = asyncio.Event()
    app.state.queue_error = None
    if app.state.tools:
        for case_id in cases.unfinished(engine):  # no other process can be working on them
            start_here(app, case_id)
    sender = asyncio.create_task(keep_sending(app))
    yield
    sender.cancel()
    await asyncio.gather(sender, return_exceptions=True)
    for job in app.state.jobs:
        job.cancel()
    await asyncio.gather(*app.state.jobs, return_exceptions=True)
    if app.state.tools:
        await app.state.tools.close()
    if app.state.workspaces:
        app.state.workspaces.close()
    engine.dispose()


def start_here(app: FastAPI, case_id: str, workspace=None) -> None:
    """Without Redis the API process does the work itself. Fine for one laptop."""

    async def job():
        try:
            async with app.state.free:
                if workspace is not None:
                    await process(workspace, case_id)
                else:
                    await process(app.state.engine, case_id, await app.state.tools.get())
        except Busy:
            await asyncio.sleep(config.lease_seconds() / 3)
            start_here(app, case_id, workspace)
        except Exception:
            log.exception("case %s failed", case_id)
            if app.state.tools:
                app.state.tools.restart()

    task = asyncio.create_task(job())
    app.state.jobs.add(task)
    task.add_done_callback(app.state.jobs.discard)


async def keep_sending(app: FastAPI) -> None:
    """Moves messages from the outbox to the queue: at once after a change, and every 2 seconds."""
    if app.state.workspaces:
        await app.state.workspaces.dispatch(app, start_here)
        return
    engine, loop = app.state.engine, asyncio.get_running_loop()
    if app.state.tools:
        def publish(case_id):
            loop.call_soon_threadsafe(start_here, app, case_id)
    else:
        from .worker import run_case

        def publish(case_id):
            run_case.apply_async((case_id,), retry=False)

    rounds = 0
    while True:
        try:
            if rounds % 10 == 0:
                await run_in_threadpool(outbox.rescue, engine)
            if rounds % 1800 == 0:
                await run_in_threadpool(outbox.clean, engine)
            await run_in_threadpool(outbox.send, engine, publish)
            app.state.queue_error = None
        except Exception as error:
            if app.state.queue_error is None:  # say it once, not every 2 seconds
                log.warning("the queue cannot be reached, messages wait: %s", error)
            app.state.queue_error = type(error).__name__
        rounds += 1
        app.state.wake.clear()
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(app.state.wake.wait(), 2)


def reviewer(request: Request, x_reviewer_key: Annotated[str, Header()] = "") -> str:
    if config.personal():
        owner = auth.current(request)
        if not owner:
            raise HTTPException(401, "Sign in to continue.")
        request.state.engine = request.app.state.workspaces.open(owner)
        return "You"
    request.state.engine = request.app.state.engine
    if config.demo():
        return "Demo reviewer"
    for key, name in config.reviewers().items():
        if hmac.compare_digest(key.encode(), x_reviewer_key.encode()):
            return name
    if name := auth.current(request):
        return name
    raise HTTPException(401, "Sign in to continue.")


Reviewer = Annotated[str, Depends(reviewer)]
app = FastAPI(title="LedgerCrew", lifespan=lifespan)
app.include_router(auth.router)


@app.middleware("http")
async def private_cache(request, call_next):
    response = await call_next(request)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "private, no-store"
    return response


class Answer(BaseModel):
    question: str
    action: Literal["approve", "reject", "correct"]
    note: str = Field("", max_length=500)
    po_number: str | None = Field(None, max_length=40)


@app.get("/api/health")
def health(request: Request):
    # Render polls this endpoint continuously. Do not wake idle Neon compute.
    if config.personal() and request.app.state.engine.dialect.name == "postgresql":
        return {"ok": True, "storage": "postgresql"}
    with request.app.state.engine.connect() as conn:
        conn.execute(sa.text("select 1"))
    return {"ok": True}


@app.get("/api/info")
def info(name: Reviewer):
    samples = [] if config.personal() else sorted(p.stem for p in (ROOT / "samples").glob("*.txt"))
    return {"personal": config.personal(), "reviewer": name,
            "demo": config.demo(), "scripted": config.scripted(),
            "uploads": config.uploads(),
            "persistent": config.database_url().startswith("postgresql"),
            "model": "scripted" if config.scripted() else config.gemini_model(),
            "samples": samples}


def wake(request):
    if config.personal():
        request.app.state.workspaces.pending.put_nowait(request.state.engine)
    else:
        request.app.state.wake.set()


async def open_case(request: Request, name: str, text: str, who: str,
                    pdf: bytes | None = None) -> dict:
    engine = request.state.engine
    if await run_in_threadpool(cases.created_last_hour, engine) >= config.max_cases_per_hour():
        raise HTTPException(429, "Too many invoices in the last hour. Try again later.")
    case_id = await run_in_threadpool(cases.create, engine, name, text, who, pdf=pdf)
    wake(request)
    return {"case_id": case_id}


@app.post("/api/cases", status_code=202)
async def upload(request: Request, file: UploadFile, who: Reviewer):
    if not config.uploads():
        raise HTTPException(403, "Uploads are off here, because every visitor can see every case.")
    data = await file.read(documents.MAX_BYTES + 1)
    name = Path(file.filename or "invoice").name[:80]
    try:
        text = await run_in_threadpool(documents.read_file, name, data)
    except documents.Unreadable as error:
        raise HTTPException(422, str(error)) from None
    pdf = data if config.personal() and data.startswith(b"%PDF") else None
    return await open_case(request, name, text, who, pdf)


@app.post("/api/samples/{name}", status_code=202)
async def use_sample(request: Request, name: str, who: Reviewer):
    if name not in info(who)["samples"]:
        raise HTTPException(404, "There is no such sample.")
    text = (ROOT / "samples" / f"{name}.txt").read_text(encoding="utf-8")
    return await open_case(request, f"{name}.txt", text, who)


@app.get("/api/cases")
def list_cases(request: Request, _: Reviewer):
    rows = []
    for case in cases.recent(request.state.engine):
        view = case["view"]
        invoice = view.get("invoice") or {}
        rows.append({
            "case_id": case["case_id"], "name": case["name"],
            "status": case["status"], "label": case["label"],
            "created": case["created"], "supplier": invoice.get("supplier_name"),
            "invoice_number": invoice.get("invoice_number"), "total": invoice.get("total"),
            "findings": len(view.get("findings") or []), "outcome": view.get("outcome"),
        })
    return rows


def must_get(request: Request, case_id: str) -> dict:
    case = cases.get(request.state.engine, case_id)
    if case is None:
        raise HTTPException(404, "There is no such case.")
    return case


@app.get("/api/cases/{case_id}")
def get_case(request: Request, case_id: str, _: Reviewer):
    case = must_get(request, case_id)
    return {k: case[k] for k in ("case_id", "name", "status", "created", "document", "error")} | {
        "view": case["view"], "label": case["label"], "has_pdf": case["has_pdf"]
    }


@app.get("/api/pdfs")
def pdf_archive(request: Request, _: Reviewer):
    if not config.personal():
        raise HTTPException(404, "Private workspace required.")
    c = db.cases.c
    query = (sa.select(c.case_id, c.name, c.label, c.created)
             .join(db.pdfs, db.pdfs.c.case_id == c.case_id).order_by(c.created.desc()))
    with request.state.engine.connect() as conn:
        return [dict(row) for row in conn.execute(query).mappings()]


@app.get("/api/cases/{case_id}/pdf")
def original_pdf(request: Request, case_id: str, _: Reviewer, download: bool = False):
    if not config.personal():
        raise HTTPException(404, "Private workspace required.")
    query = (sa.select(db.cases.c.name, db.pdfs.c.content)
             .join(db.pdfs, db.pdfs.c.case_id == db.cases.c.case_id)
             .where(db.cases.c.case_id == case_id))
    with request.state.engine.connect() as conn:
        row = conn.execute(query).first()
    if row is None:
        raise HTTPException(404, "No original PDF available.")
    name = row.name.replace(chr(92), "/").split("/")[-1]
    if not name.lower().endswith(".pdf"):
        name += ".pdf"
    mode = "attachment" if download else "inline"
    return Response(row.content, media_type="application/pdf", headers={
        "Content-Disposition": f"{mode}; filename*=UTF-8''{quote(name, safe='')}",
        "X-Content-Type-Options": "nosniff",
        "Cross-Origin-Resource-Policy": "same-origin",
        "Content-Security-Policy": "frame-ancestors 'self'",
    })


class Label(BaseModel):
    label: str = Field(max_length=80)


@app.post("/api/cases/{case_id}/label")
def edit_label(request: Request, case_id: str, body: Label, _: Reviewer):
    if not config.personal():
        raise HTTPException(404, "Labels require a private workspace.")
    label = body.label.strip() or None
    with request.state.engine.begin() as conn:
        updated = conn.execute(
            db.cases.update().where(db.cases.c.case_id == case_id).values(label=label)
        )
        if not updated.rowcount:
            raise HTTPException(404, "There is no such case.")
    return {"label": label}


@app.post("/api/cases/{case_id}/answer", status_code=202)
async def answer_case(request: Request, case_id: str, answer: Answer, who: Reviewer):
    case = await run_in_threadpool(must_get, request, case_id)
    if case["status"] != "waiting" or case["view"].get("question") != answer.question:
        raise HTTPException(409, "This case has changed. Look at it again before you decide.")
    if answer.action == "approve" and not answer.note.strip():
        raise HTTPException(422, "Write why you approve it although there are problems.")
    if answer.action == "correct" and not (answer.po_number or "").strip():
        raise HTTPException(422, "Enter the right purchase order number.")
    fields = {"po_number": answer.po_number.strip().upper()} if answer.po_number else {}
    saved = await run_in_threadpool(cases.answer, request.state.engine, case_id, {
        "question": answer.question, "action": answer.action, "note": answer.note.strip(),
        "fields": fields, "reviewer": who,
    })
    if not saved:
        raise HTTPException(409, "Someone else has just answered this case.")
    wake(request)
    return {"ok": True}


@app.post("/api/cases/{case_id}/retry", status_code=202)
async def retry_case(request: Request, case_id: str, who: Reviewer):
    await run_in_threadpool(must_get, request, case_id)
    if not await run_in_threadpool(cases.retry, request.state.engine, case_id, who):
        raise HTTPException(409, "Only a failed case can be tried again.")
    wake(request)
    return {"ok": True}


@app.get("/api/cases/{case_id}/history")
def get_history(request: Request, case_id: str, _: Reviewer):
    must_get(request, case_id)
    found = history.read(request.state.engine, case_id)
    fields = ("number", "at", "who", "what", "detail")
    return {"entries": [{k: e[k] for k in fields} for e in found["entries"]],
            "intact": found["broken_at"] is None, "broken_at": found["broken_at"]}


@app.get("/api/system")
def get_system(request: Request, _: Reviewer):
    state = request.app.state
    local = state.tools or config.personal()
    return system.overview(request.state.engine) | {
        "queue": {"kind": "inside the website process" if local else "Redis and Celery",
                  "error": state.queue_error, "waiting": outbox.waiting(request.state.engine)}}


@app.post("/api/demo/reset")
def reset_demo(request: Request):
    if not config.demo():
        raise HTTPException(404, "Only the demo can be reset.")
    if cases.working(request.app.state.engine):
        raise HTTPException(409, "An invoice is still being checked. Try again in a moment.")
    reset(request.app.state.engine)
    return {"ok": True}


@app.get("/api/results")
def results(_: Reviewer):
    """The saved stress test, see evals/stress.py."""
    return json.loads((ROOT / "evals" / "results" / "stress.json").read_text())


@app.get("/api/orders")
def orders(request: Request, _: Reviewer):
    o, v, lines = db.purchase_orders, db.vendors, db.po_lines
    with request.state.engine.connect() as conn:
        result = [dict(r) for r in conn.execute(
            sa.select(o.c.po_number, o.c.order_date, v.c.name.label("vendor"))
            .join(v, v.c.gstin == o.c.vendor_gstin).order_by(o.c.po_number)).mappings()]
        rows = conn.execute(sa.select(lines).order_by(lines.c.line_no)).mappings().all()
    for order in result:
        order["lines"] = [
            {"description": r["description"], "ordered": r["ordered"], "received": r["received"],
             "billed": r["billed"], "price": rupees(r["unit_price"])}
            for r in rows if r["po_number"] == order["po_number"]
        ]
    return result


if (ROOT / "web" / "dist").is_dir():
    app.mount("/", StaticFiles(directory=ROOT / "web" / "dist", html=True))
