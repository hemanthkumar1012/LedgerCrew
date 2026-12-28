"""Where LangGraph keeps the state of each case."""

from contextlib import asynccontextmanager

from . import config


def is_postgres() -> bool:
    return config.database_url().startswith("postgresql")


@asynccontextmanager
async def open_checkpointer(setup: bool = False, *, path=None):
    if is_postgres():
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

        url = config.database_url().replace("postgresql+psycopg://", "postgresql://", 1)
        async with AsyncPostgresSaver.from_conn_string(url) as saver:
            if setup:
                await saver.setup()
            yield saver
    else:
        from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

        async with AsyncSqliteSaver.from_conn_string(path or config.checkpoint_db()) as saver:
            yield saver
