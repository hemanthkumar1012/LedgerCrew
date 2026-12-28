from fastapi.testclient import TestClient

from ledgercrew.api import app


def test_private_desks(tmp_path, monkeypatch):
    monkeypatch.delenv("NEON_DATABASE_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/auth.db")
    monkeypatch.setenv("MODEL", "scripted")
    monkeypatch.setenv("PERSONAL_WORKSPACES", "1")
    monkeypatch.setenv("DEMO", "1")
    monkeypatch.setenv("REVIEWERS", "Asha:old-key")
    monkeypatch.setenv("UPLOADS", "1")
    first = {"email": "a@example.org", "password": "first test password"}
    second = dict(first, email="b@example.org")
    with TestClient(app) as client:
        assert client.get("/api/cases", headers={"X-Reviewer-Key": "old-key"}).status_code == 401
        assert client.post("/api/signup", json=first).status_code == 201
        assert client.get("/api/orders").json() == []
        assert client.get("/api/info").json()["samples"] == []
        assert client.post("/api/samples/01_clean").status_code == 404
        assert client.post("/api/demo/reset").status_code == 404
        result = client.post("/api/cases", files={"file": ("private.txt", b"private document")})
        assert result.status_code == 202
        url = "/api/cases/" + result.json()["case_id"]
        assert client.get(url).json()["document"] == "private document"
        label = {"label": "  Office supplies  "}
        assert client.post(url + "/label", json=label).is_success
        assert client.get("/api/cases").json()[0]["label"] == "Office supplies"
        assert client.get(url).json()["name"] == "private.txt"
        assert client.post(url + "/label", json={"label": "x" * 81}).status_code == 422
        assert client.post("/api/logout").is_success
        assert client.get(url).status_code == 401
        assert client.post("/api/signup", json=second).status_code == 201
        assert client.get("/api/cases").json() == []
        assert client.get(url).status_code == client.get(url + "/history").status_code == 404
        assert client.post(url + "/label", json=label).status_code == 404
        assert client.post(url + "/retry").status_code == 404
        body = {"action": "reject", "question": "test"}
        assert client.post(url + "/answer", json=body).status_code == 404
        assert sum(client.get("/api/system").json()["status"].values()) == 0
        assert client.post("/api/login", json=first).is_success
        assert client.get(url).json()["label"] == "Office supplies"
        assert client.post(url + "/label", json={"label": ""}).is_success
        assert client.get(url).json()["label"] is None
        assert client.get(url + "/history").json()["intact"]
