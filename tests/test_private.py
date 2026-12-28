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


def test_original_pdf_is_private_and_survives_restart(tmp_path, monkeypatch):
    from .test_api import make_pdf

    monkeypatch.delenv("NEON_DATABASE_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/auth.db")
    monkeypatch.setenv("PERSONAL_WORKSPACES", "1")
    monkeypatch.setenv("UPLOADS", "1")
    monkeypatch.setenv("MODEL", "scripted")
    owner = {"email": "owner@example.org", "password": "an example password"}
    pdf = make_pdf("Invoice 123")
    with TestClient(app) as client:
        assert client.post("/api/signup", json=owner).is_success
        response = client.post("/api/cases", files={"file": ("café 123.pdf", pdf)})
        path = "/api/cases/" + response.json()["case_id"]
        assert client.get(path).json()["has_pdf"]
        assert client.get("/api/pdfs").json()[0]["case_id"] == response.json()["case_id"]
    with TestClient(app) as client:
        assert client.get(path + "/pdf").status_code == 401
        assert client.post("/api/login", json=owner).is_success
        for suffix, mode in [("", "inline"), ("?download=true", "attachment")]:
            result = client.get(path + "/pdf" + suffix)
            assert result.content == pdf
            assert result.headers["content-type"] == "application/pdf"
            assert result.headers["content-disposition"].startswith(mode)
            assert "caf%C3%A9%20123.pdf" in result.headers["content-disposition"]
            assert "no-store" in result.headers["cache-control"]
        assert client.post("/api/signup", json=dict(owner, email="other@example.org")).is_success
        assert client.get("/api/pdfs").json() == []
        assert client.get(path + "/pdf").status_code == 404
        assert client.get(path + "/pdf?download=true").status_code == 404
