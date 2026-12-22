import os

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from ledgercrew import db
from ledgercrew.graph import build_graph
from ledgercrew.offline import ScriptedModel
from ledgercrew.seed import BUYER, seed


@pytest.fixture
def records(tmp_path, monkeypatch):
    """A fresh set of company records for each test."""
    url = os.getenv("TEST_DATABASE_URL") or f"sqlite:///{tmp_path}/company.db"
    monkeypatch.setenv("CHECKPOINT_DB", f"{tmp_path}/cases.db")
    monkeypatch.setenv("MODEL", "scripted")
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("AUTO_APPROVE_LIMIT", "100000")
    seed(url)
    engine = db.connect(url)
    yield engine
    engine.dispose()


class Runner:
    def __init__(self, toolbox, model=None):
        self.graph = build_graph(model or ScriptedModel(), toolbox, InMemorySaver())

    def settings(self, case_id):
        return {"configurable": {"thread_id": case_id}, "recursion_limit": 40}

    async def check(self, document, case_id="case-1"):
        return await self.graph.ainvoke(
            {"case_id": case_id, "document": document, "our_gstin": BUYER, "steps": []},
            self.settings(case_id),
        )

    async def answer(self, case_id="case-1", **answer):
        return await self.graph.ainvoke(Command(resume=answer), self.settings(case_id))


@pytest.fixture
def runner():
    return Runner
