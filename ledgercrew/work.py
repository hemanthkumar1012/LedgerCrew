"""Runs one case until it is finished or needs a person."""

import asyncio
import contextlib

from langgraph.types import Command

from . import cases, config, graph
from .models import make_model
from .seed import BUYER
from .storage import open_checkpointer
from .tools import Toolbox

SHOWN = ("invoice", "match", "findings", "notes", "refused", "outcome", "steps")


class Busy(Exception):
    """Another worker holds this case."""


class LostCase(Exception):
    """Our lease ran out and another worker took over."""


async def keep_lease(engine, case_id: str, token: str, job: asyncio.Task) -> None:
    """Ends only when the case is lost."""
    while True:
        await asyncio.sleep(config.lease_seconds() / 3)
        if not await asyncio.to_thread(cases.renew, engine, case_id, token):
            job.cancel()  # we lost the case, so stop working on it
            return


async def process(engine, case_id: str, toolbox: Toolbox | None = None) -> None:
    """`toolbox` is an open one to share. Without it, this case starts its own MCP servers."""
    token = await asyncio.to_thread(cases.claim, engine, case_id)
    if token is None:
        case = await asyncio.to_thread(cases.get, engine, case_id)
        if case and case["status"] == "running":
            raise Busy(case_id)
        return  # already finished, or waiting for a person
    lease = asyncio.create_task(keep_lease(engine, case_id, token, asyncio.current_task()))
    try:
        status = await advance(engine, case_id, token, toolbox)
    except LostCase:
        return
    except BaseException as error:
        if lease.done():
            # keep_lease cancelled us. Closing the MCP servers in the middle of a call can turn
            # that into another error, so every kind ends here.
            asyncio.current_task().uncancel()
            return
        if isinstance(error, Exception):
            text = f"{type(error).__name__}: {error}"[:300]
            await asyncio.to_thread(cases.finish, engine, case_id, token, "failed", text)
        raise
    finally:
        lease.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await lease
    await asyncio.to_thread(cases.finish, engine, case_id, token, status)


async def advance(engine, case_id: str, token: str, shared: Toolbox | None = None) -> str:
    model = make_model()
    case = await asyncio.to_thread(cases.get, engine, case_id)
    if case["workflow"] != graph.WORKFLOW:
        await asyncio.to_thread(cases.new_workflow, engine, case_id, token, graph.WORKFLOW)
        case["answer"] = None
    # Each version keeps its own steps. Saving a decision twice is safe, see record_decision.
    thread = case_id if graph.WORKFLOW == 1 else f"{case_id}:v{graph.WORKFLOW}"
    # The servers' background tasks end with an exception group; give the real error instead.
    failure = None
    checkpoint = None
    if config.personal():
        tools = Toolbox(engine.url.render_as_string(hide_password=False))
        if engine.dialect.name == "postgresql":
            thread = f"{engine.url.query['options']}:{thread}"
        else:
            checkpoint = engine.url.database + ".checkpoints"
    else:
        tools = contextlib.nullcontext(shared) if shared else Toolbox()
    settings = {"configurable": {"thread_id": thread}, "recursion_limit": 40}
    async with tools as toolbox, open_checkpointer(path=checkpoint) as saver:
        try:
            workflow = graph.build_graph(model, toolbox, saver)
            state = await workflow.aget_state(settings)
            if state.values.get("outcome") and not state.next:
                return "done"
            if not state.values or not state.next:
                # New, or a crash left nothing that can be continued.
                start = {"case_id": case_id, "our_gstin": BUYER, "steps": [],
                         "document": case["document"]}
            elif state.interrupts:
                answer = case["answer"]
                # An answer belongs to one question. After a crash it must not be used for the
                # next question by mistake.
                if not answer or answer["question"] != state.interrupts[0].id:
                    return "waiting"
                start = Command(resume=answer)
            else:
                start = None  # a worker stopped half-way: go on from the last saved step

            # "sync" saves each step before the next one starts. The default saves in the
            # background, and a crash at the wrong moment then loses steps.
            async for values in workflow.astream(
                start, settings, stream_mode="values", durability="sync"
            ):
                view = {k: values.get(k) for k in SHOWN}
                if not await asyncio.to_thread(cases.show, engine, case_id, token, view):
                    raise LostCase(case_id)
            state = await workflow.aget_state(settings)
            if state.interrupts:
                view = {k: state.values.get(k) for k in SHOWN}
                view["question"] = state.interrupts[0].id
                await asyncio.to_thread(cases.show, engine, case_id, token, view)
                return "waiting"
            if not state.values.get("outcome"):
                raise RuntimeError("the workflow ended without a decision")
            return "done"
        except Exception as error:
            failure = error
    raise failure
