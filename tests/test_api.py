import io
import os
import signal
import subprocess
import time

import pytest
from fastapi.testclient import TestClient

from ledgercrew.api import app

from .test_workflow import sample

KEY = {"X-Reviewer-Key": "secret-a"}


@pytest.fixture
def client(records, monkeypatch):
    monkeypatch.delenv("DEMO", raising=False)
    monkeypatch.setenv("REVIEWERS", "Asha:secret-a,Ravi:secret-r")
    with TestClient(app) as client:
        yield client


def upload(client, name, data):
    return client.post("/api/cases", files={"file": (name, data)}, headers=KEY)


def wait(client, case_id, *wanted):
    for _ in range(200):
        case = client.get(f"/api/cases/{case_id}", headers=KEY).json()
        if case["status"] in wanted:
            return case
        time.sleep(0.1)
    raise AssertionError(case)


def make_pdf(text):
    from reportlab.pdfgen.canvas import Canvas

    out = io.BytesIO()
    page = Canvas(out)
    for i, line in enumerate(text.splitlines()):
        page.drawString(40, 800 - 16 * i, line)
    page.save()
    return out.getvalue()


def test_key_is_needed(client):
    assert client.get("/api/cases").status_code == 401
    assert client.get("/api/cases", headers={"X-Reviewer-Key": "wrong"}).status_code == 401
    assert client.get("/api/info", headers=KEY).json()["reviewer"] == "Asha"


def test_server_does_not_start_open_by_accident(records, monkeypatch):
    monkeypatch.delenv("DEMO", raising=False)
    monkeypatch.delenv("REVIEWERS", raising=False)
    with pytest.raises(RuntimeError), TestClient(app):
        pass


def test_pdf_to_decision(client):
    case_id = upload(client, "a.pdf", make_pdf(sample("05_price_raised"))).json()["case_id"]
    case = wait(client, case_id, "waiting")
    assert [f["code"] for f in case["view"]["findings"]] == ["price"]
    url = f"/api/cases/{case_id}/answer"
    body = {"question": case["view"]["question"], "action": "approve", "note": ""}
    assert client.post(url, json=body, headers=KEY).status_code == 422  # a reason is needed
    old = {**body, "note": "agreed", "question": "old"}
    assert client.post(url, json=old, headers=KEY).status_code == 409
    assert client.post(url, json={**body, "note": "agreed"}, headers=KEY).status_code == 202
    case = wait(client, case_id, "done")
    assert case["view"]["outcome"] == {"status": "approved", "decided_by": "person"}
    assert any("Asha: approve" in s["text"] for s in case["view"]["steps"])


@pytest.mark.parametrize("name, data", [
    ("a.txt", b"  "), ("a.exe", b"MZ"), ("a.pdf", b"%PDF-broken"), ("a.txt", b"\xff\xfe\xfa"),
    ("a.txt", b"x" * 2_100_000), ("a.pdf", make_pdf("")),
])
def test_bad_files_are_refused(client, name, data):
    assert upload(client, name, data).status_code == 422


def test_hourly_limit(client, monkeypatch):
    monkeypatch.setenv("MAX_CASES_PER_HOUR", "1")
    assert upload(client, "a.txt", sample("01_clean")).status_code == 202
    assert upload(client, "a.txt", sample("01_clean")).status_code == 429


def test_sample_names_cannot_leave_the_folder(client):
    # 405 when the built website is mounted, 404 when it is not
    assert client.post("/api/samples/..%2Fpyproject", headers=KEY).status_code in (404, 405)


def test_lists(client):
    case_id = client.post("/api/samples/01_clean", headers=KEY).json()["case_id"]
    wait(client, case_id, "done")
    assert client.get("/api/cases", headers=KEY).json()[0]["invoice_number"] == "SS/26/211"
    order = client.get("/api/orders", headers=KEY).json()[0]
    assert order["po_number"] == "PO-1001" and order["lines"][0]["billed"] == 40


def test_uploads_can_be_turned_off(client, monkeypatch):
    monkeypatch.setenv("UPLOADS", "0")
    assert upload(client, "a.txt", sample("01_clean")).status_code == 403
    assert client.post("/api/samples/01_clean", headers=KEY).status_code == 202


def test_only_the_demo_can_be_reset(client, monkeypatch):
    case_id = client.post("/api/samples/01_clean", headers=KEY).json()["case_id"]
    wait(client, case_id, "done")
    assert client.post("/api/demo/reset", headers=KEY).status_code == 404
    monkeypatch.setenv("DEMO", "1")
    assert client.post("/api/demo/reset").status_code == 200
    assert client.get("/api/cases").json() == []
    # The same sample is clean again for the next visitor.
    case_id = client.post("/api/samples/01_clean").json()["case_id"]
    assert wait(client, case_id, "done")["view"]["outcome"]["status"] == "approved"


def test_reset_waits_for_a_running_case(client, monkeypatch):
    monkeypatch.setenv("DEMO", "1")
    case_id = client.post("/api/samples/01_clean").json()["case_id"]
    assert client.post("/api/demo/reset").status_code == 409
    wait(client, case_id, "done")


def test_servers_are_kept_and_replaced_when_they_die(client):
    """Without Redis the MCP servers stay open. If they are killed, the next case gets new ones."""
    def servers():
        found = subprocess.run(["pgrep", "-P", str(os.getpid()), "-f", "mcp_servers"],
                               capture_output=True, text=True, check=False)
        return set(map(int, found.stdout.split()))

    def run(name):
        case_id = client.post(f"/api/samples/{name}", headers=KEY).json()["case_id"]
        return case_id, wait(client, case_id, "done", "failed", "waiting")

    run("01_clean")
    first = servers()
    run("02_no_po_number")
    assert len(first) == 4 and servers() == first
    for pid in first:
        os.kill(pid, signal.SIGKILL)
    case_id, case = run("04_bank_changed")
    if case["status"] == "failed":
        client.post(f"/api/cases/{case_id}/retry", headers=KEY)
        case = wait(client, case_id, "waiting")
    # A dead tool can never lead to an approval.
    assert case["status"] == "waiting"
    assert run("05_price_raised")[1]["status"] == "waiting"


def test_saved_stress_results_are_served(client):
    assert client.get("/api/results", headers=KEY).json()["total"]["person"] > 0


def test_account_lifecycle(client, monkeypatch):
    login = {"email": "review@example.org", "password": "long test passphrase"}
    assert client.post("/api/signup", json=login).status_code == 403
    signup = dict(login, invite="secret-a")
    assert client.post("/api/signup", json=signup).status_code == 201
    assert client.get("/api/info").json()["reviewer"] == "Asha"
    token = client.cookies["lc_session"]
    assert client.post("/api/signup", json=signup).status_code == 409
    assert client.post("/api/logout").is_success
    client.cookies.set("lc_session", token)
    assert client.get("/api/cases").status_code == 401
    client.cookies.clear()
    wrong = dict(login, password="incorrect password")
    assert client.post("/api/login", json=wrong).status_code == 401
    assert client.post("/api/login", json=login).is_success
    assert client.get("/api/cases").is_success
    monkeypatch.setenv("REVIEWERS", "Ravi:secret-r")
    assert client.get("/api/cases").status_code == 401


def test_demo_account_cannot_enter_private_workspace(client, monkeypatch):
    login = {"email": "demo@example.org", "password": "long test passphrase"}
    monkeypatch.setenv("DEMO", "1")
    assert client.post("/api/signup", json=login).status_code == 201
    assert client.post("/api/demo/reset").is_success
    assert client.post("/api/login", json=login).is_success
    monkeypatch.delenv("DEMO")
    assert client.get("/api/cases").status_code == 401
    assert client.post("/api/login", json=login).status_code == 401


def test_browser_session_expiry(client, records):
    from ledgercrew import auth

    login = {"email": "expiry@example.org", "password": "long test passphrase"}
    assert client.get("/api/session").json()["active"] is False
    assert client.post("/api/signup", json=dict(login, password="short")).status_code == 422
    response = client.post("/api/signup", json=dict(login, invite="secret-a"))
    assert "HttpOnly" in response.headers["set-cookie"]
    assert client.get("/api/session").json()["active"] is True
    with records.begin() as conn:
        conn.execute(auth.sessions.update().values(expires=0))
    assert client.get("/api/session").json()["active"] is False
    assert client.get("/api/cases").status_code == 401
