"""Private desks run on the single-instance SQLite deployment."""

import asyncio
import logging
import re
from pathlib import Path
from threading import Lock

from . import db, outbox

log = logging.getLogger("ledgercrew")


class Workspaces:
    def __init__(self, engine):
        if engine.dialect.name != "sqlite" or engine.url.database == ":memory:":
            raise RuntimeError("Personal workspaces require a file-backed SQLite database")
        self.root = Path(engine.url.database).resolve().parent / "workspaces"
        self.engines = {}
        self.lock = Lock()
        self.pending = asyncio.Queue()

    def open(self, owner):
        if not re.fullmatch(r"personal_[a-f0-9]{32}", owner):
            raise ValueError("Invalid workspace")
        with self.lock:
            if owner not in self.engines:
                path = self.root / owner / "records.db"
                engine = db.connect(f"sqlite:///{path.as_posix()}")
                db.create_tables(engine)
                self.engines[owner] = engine
            return self.engines[owner]

    async def dispatch(self, app, start):
        loop = asyncio.get_running_loop()
        for path in self.root.glob("personal_*/records.db"):
            self.pending.put_nowait(await asyncio.to_thread(self.open, path.parent.name))
        while True:
            try:
                engine = await asyncio.wait_for(self.pending.get(), timeout=60)
                batch = [engine]
            except TimeoutError:
                with self.lock:
                    batch = list(self.engines.values())
            for engine in batch:

                def publish(case_id, target=engine):
                    loop.call_soon_threadsafe(start, app, case_id, target)

                try:
                    await asyncio.to_thread(outbox.rescue, engine)
                    await asyncio.to_thread(outbox.send, engine, publish)
                    await asyncio.to_thread(outbox.clean, engine)
                except Exception:
                    log.exception("Could not dispatch private workspace jobs")
                    loop.call_later(5, self.pending.put_nowait, engine)

    def close(self):
        for engine in self.engines.values():
            engine.dispose()
