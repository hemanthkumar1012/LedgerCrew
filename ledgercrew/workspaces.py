"""Separate workspace data by PostgreSQL schema or local SQLite file."""

import asyncio
import logging
import re
from pathlib import Path
from threading import Lock

import sqlalchemy as sa

from . import auth, db, outbox

log = logging.getLogger("ledgercrew")


class Workspaces:
    def __init__(self, engine):
        self.accounts = engine
        self.root = None
        if engine.dialect.name == "sqlite":
            if engine.url.database == ":memory:":
                raise RuntimeError("Personal workspaces require durable storage")
            self.root = Path(engine.url.database).resolve().parent / "workspaces"
        self.engines = {}
        self.lock = Lock()
        self.pending = asyncio.Queue()

    def open(self, owner):
        if not re.fullmatch(r"personal_[a-f0-9]{32}", owner):
            raise ValueError("Invalid workspace")
        with self.lock:
            if owner not in self.engines:
                if self.root:
                    path = self.root / owner / "records.db"
                    engine = db.connect(f"sqlite:///{path.as_posix()}")
                    db.create_tables(engine)
                else:
                    engine = self.postgres_workspace(owner)
                self.engines[owner] = engine
            return self.engines[owner]

    def postgres_workspace(self, owner):
        with self.accounts.begin() as conn:
            conn.execute(sa.schema.CreateSchema(owner, if_not_exists=True))
        url = self.accounts.url.update_query_dict({"options": f"-csearch_path={owner},public"})
        engine = db.connect(url.render_as_string(hide_password=False))
        with engine.begin() as conn:
            if conn.scalar(sa.text("SELECT current_schema()")) != owner:
                raise RuntimeError("Workspace schema selection failed")
            conn.execute(sa.text("SELECT pg_advisory_xact_lock(20261223)"))
            # Fail closed if a pre-existing shared table would be visible via public.
            public = set(sa.inspect(conn).get_table_names(schema="public"))
            if public.intersection(db.metadata.tables):
                raise RuntimeError("Use a dedicated empty PostgreSQL database")
            db.metadata.create_all(conn)
            db.add_missing_columns(conn)
        return engine

    def owners(self):
        if self.root:
            return [path.parent.name for path in self.root.glob("personal_*/records.db")]
        with self.accounts.connect() as conn:
            return list(conn.scalars(sa.select(auth.users.c.scope).where(
                auth.users.c.scope.startswith("personal_"))))

    async def dispatch(self, app, start):
        loop = asyncio.get_running_loop()
        for owner in await asyncio.to_thread(self.owners):
            try:
                engine = await asyncio.to_thread(self.open, owner)
            except Exception:
                log.exception("Workspace recovery failed")
                continue
            self.pending.put_nowait(engine)
            if not self.root:
                # Recheck interrupted work after a previous process's lease expires.
                loop.call_later(90, self.pending.put_nowait, engine)
        while True:
            try:
                engine = await asyncio.wait_for(self.pending.get(), timeout=60)
                batch = [engine]
            except TimeoutError:
                if not self.root:
                    # Avoid waking a suspended Neon compute for idle accounts.
                    continue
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
