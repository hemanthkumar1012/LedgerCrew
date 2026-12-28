"""Run against an empty disposable PostgreSQL database, never the live service."""
import os
import time
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ledgercrew.api import app

from .test_api import make_pdf


@pytest.mark.skipif(not os.getenv("TEST_PERSONAL_POSTGRES"), reason="needs dedicated Postgres")
def test_postgres_restart(monkeypatch):
    monkeypatch.setenv("NEON_DATABASE_URL", os.environ["TEST_PERSONAL_POSTGRES"])
    monkeypatch.setenv("PERSONAL_WORKSPACES", "1")
    monkeypatch.setenv("MODEL", "scripted")
    monkeypatch.setenv("UPLOADS", "1")
    monkeypatch.setenv("SCRIPTED_DELAY", "0")
    user = {"email": f"{uuid.uuid4().hex}@example.org", "password": uuid.uuid4().hex}
    sample = make_pdf(Path("samples/05_price_raised.txt").read_text(encoding="utf-8"))
    with TestClient(app) as client:
        assert client.get("/api/health").json()["storage"] == "postgresql"
        assert client.post("/api/signup", json=user).is_success
        assert client.get("/api/info").json()["persistent"]
        response = client.post("/api/cases", files={"file": ("check.pdf", sample)})
        path = "/api/cases/" + response.json()["case_id"]
        assert client.post(path + "/label", json={"label": "Saved"}).is_success
        for _ in range(90):
            case = client.get(path).json()
            if case["status"] not in ("queued", "running"):
                break
            time.sleep(1)
        assert case["status"] == "waiting", case.get("error")
    with TestClient(app) as client:
        assert client.post("/api/login", json=user).is_success
        assert client.get(path + "/pdf?download=true").content == sample
        assert client.get(path).json()["label"] == "Saved"
        assert client.get(path + "/history").json()["intact"]
        assert client.get("/api/cases").json()[0]["case_id"] == case["case_id"]
        other = dict(user, email=f"{uuid.uuid4().hex}@example.org")
        assert client.post("/api/signup", json=other).is_success
        assert client.get("/api/cases").json() == []
        assert client.get(path).status_code == 404
        assert client.post("/api/login", json=user).is_success
        body = {"action": "reject", "question": case["view"]["question"], "note": "test"}
        assert client.post(path + "/answer", json=body).is_success
        for _ in range(90):
            result = client.get(path).json()
            if result["status"] not in ("queued", "running"):
                break
            time.sleep(1)
        assert result["status"] == "done", result.get("error")
        assert result["view"]["outcome"]["status"] == "rejected"
