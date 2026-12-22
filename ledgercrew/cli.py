import argparse
import asyncio
import json
import os
import uuid
from pathlib import Path

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.types import Command

from . import config
from .graph import build_graph
from .seed import BUYER, seed
from .tools import Toolbox


def make_model(offline: bool):
    if offline:
        from .offline import ScriptedModel

        return ScriptedModel()
    from langchain_google_genai import ChatGoogleGenerativeAI

    key = os.getenv("GEMINI_API_KEY")
    if not key:
        raise SystemExit("Set GEMINI_API_KEY in .env, or add --offline to use the scripted model.")
    return ChatGoogleGenerativeAI(
        model=config.gemini_model(), google_api_key=key, timeout=60, max_retries=3
    )


async def run(args) -> None:
    if args.offline:
        print("Offline: a scripted model is used, not an AI.\n")
    model = make_model(args.offline)
    document = Path(args.file).read_text(encoding="utf-8") if args.command == "check" else None
    async with (
        Toolbox() as toolbox,
        AsyncSqliteSaver.from_conn_string(config.checkpoint_db()) as saver,
    ):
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
    check = commands.add_parser("check", help="check one invoice (a text file)")
    check.add_argument("file")
    review = commands.add_parser("review", help="answer a case that waits for a person")
    review.add_argument("case_id")
    review.add_argument("action", choices=["approve", "reject", "correct"])
    review.add_argument("--note", default="")
    review.add_argument("--po", help="the right PO number, with 'correct'")
    for p in (check, review):
        p.add_argument("--offline", action="store_true", help="scripted model, no API key")
    args = parser.parse_args()
    if args.command == "seed":
        seed()
        print(f"Sample records written to {config.database_url()}")
    else:
        asyncio.run(run(args))


if __name__ == "__main__":
    main()
