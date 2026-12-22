import argparse
import asyncio
import json
import os
import uuid
from pathlib import Path

from langgraph.types import Command

from . import config
from .graph import build_graph
from .models import MissingKey, make_model
from .seed import BUYER, seed
from .storage import open_checkpointer
from .tools import Toolbox


async def run(args) -> None:
    if args.offline:
        print("Offline: a scripted model is used, not an AI.\n")
    model = make_model()
    document = Path(args.file).read_text(encoding="utf-8") if args.command == "check" else None
    async with Toolbox() as toolbox, open_checkpointer(setup=True) as saver:
        graph = build_graph(model, toolbox, saver)
        case_id = getattr(args, "case_id", None) or uuid.uuid4().hex[:8]
        settings = {"configurable": {"thread_id": case_id}, "recursion_limit": 40}
        if args.command == "check":
            start = {"case_id": case_id, "our_gstin": BUYER, "document": document, "steps": []}
        else:
            state = await graph.aget_state(settings)
            if not state.interrupts:
                print(f"Case {case_id} is not waiting for a person.")
                return
            fields = {"po_number": args.po} if args.po else {}
            start = Command(resume={"action": args.action, "note": args.note, "fields": fields})

        async for update in graph.astream(start, settings, stream_mode="updates"):
            for change in update.values():
                for s in (change.get("steps") or []) if isinstance(change, dict) else []:
                    tools = f"  [tools: {', '.join(s['tools'])}]" if s.get("tools") else ""
                    print(f"{s['who']:>10}  {s['text']}{tools}")

        state = await graph.aget_state(settings)
        if state.interrupts:
            case = state.interrupts[0].value
            print(f"\nA PERSON MUST DECIDE (case {case_id})")
            for f in case["findings"]:
                print(f"  - {f['message']}")
            for n in case["notes"]:
                print(f"  earlier: {n['text']}")
            if case["refused"]:
                print(f"  ! {case['refused']}")
            offline = " --offline" if args.offline else ""
            print(f"\nledgercrew review {case_id} approve|reject|correct --note \"why\"{offline}")
        else:
            print(f"\nResult: {json.dumps(state.values['outcome'])} (case {case_id})")


def main() -> None:
    parser = argparse.ArgumentParser(prog="ledgercrew")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("seed", help="reset the company records to the sample data")
    serve = commands.add_parser("serve", help="start the website")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--demo", action="store_true", help="sample data, no reviewer key")
    check = commands.add_parser("check", help="check one invoice (a text file)")
    check.add_argument("file")
    review = commands.add_parser("review", help="answer a case that waits for a person")
    review.add_argument("case_id")
    review.add_argument("action", choices=["approve", "reject", "correct"])
    review.add_argument("--note", default="")
    review.add_argument("--po", help="the right PO number, with 'correct'")
    for p in (check, review, serve):
        p.add_argument("--offline", action="store_true", help="scripted model, no API key")
    args = parser.parse_args()
    if getattr(args, "offline", False):
        os.environ["MODEL"] = "scripted"
    if args.command == "seed":
        seed()
        print("Sample records written")
    elif args.command == "serve":
        if args.demo:
            os.environ["DEMO"] = "1"
        if not config.scripted() and not os.getenv("GEMINI_API_KEY"):
            raise SystemExit("Set GEMINI_API_KEY in .env, or add --offline.")
        import uvicorn

        uvicorn.run("ledgercrew.api:app", host=args.host, port=args.port)
    else:
        try:
            asyncio.run(run(args))
        except MissingKey as error:
            raise SystemExit(f"{error}. Add it to .env, or use --offline.") from None


if __name__ == "__main__":
    main()
