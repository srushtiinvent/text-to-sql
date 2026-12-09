"""API: free daily allowance, visitors' own keys, the 'add your key' signal, and uploads."""
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("T2S_CONFIG", str(ROOT / "config.deploy.toml"))
os.environ.setdefault("T2S_UPLOAD_DIR", str(ROOT / ".pytest_cache" / "t2s-uploads"))

from api import main  # noqa: E402
from t2s.llm import KeyedGateway  # noqa: E402

KEY = {"X-Provider-Key-Gemini": "AIzaSyAbc123456789"}


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(main.cfg, "rate_limit_per_minute", 100)
    monkeypatch.setattr(main.cfg, "free_questions_per_day", 3)
    main._hits.clear()
    main._free.clear()
    with TestClient(main.app) as c:
        calls = []

        async def fake_ask(database, question, evidence="", on_event=None, *, llm=None, cfg=None):
            calls.append({"database": database, "llm": llm, "cfg": cfg})
            errors = c.next_errors or [None]
            return {"id": "t", "database": database, "question": question,
                    "candidates": [{"error": e, "error_kind": "llm" if e else None} for e in errors]}

        monkeypatch.setattr(main.state["pipeline"], "ask", fake_ask)
        c.calls, c.next_errors = calls, None
        yield c
    main._free.clear()


def ask(c, headers=None, database="shop"):
    return c.post("/api/ask", json={"database": database, "question": "how many staff?"}, headers=headers or {})


def test_free_allowance_then_guide_signal(client):
    assert client.get("/api/quota").json()["free_left"] == 3
    for _ in range(3):
        assert ask(client).status_code == 200
    r = ask(client)
    assert r.status_code == 429 and r.json()["detail"]["code"] == "free_questions_used"
    assert client.get("/api/quota").json()["free_left"] == 0


def test_own_key_skips_allowance_and_uses_visitor_models(client):
    for _ in range(5):
        assert ask(client, KEY).status_code == 200
    call = client.calls[-1]
    assert isinstance(call["llm"], KeyedGateway)
    assert call["llm"].headers == {"X-Provider-Key-Gemini": "AIzaSyAbc123456789"}
    assert {c.model for c in call["cfg"].candidates} == {main.cfg.byok_models["gemini"]}
    assert client.get("/api/quota").json()["free_left"] == 3  # untouched


def test_site_quota_exhausted_is_reported(client):
    client.next_errors = ["LLM call failed: gateway 429 own_keys_required: add your own key"] * 5
    assert ask(client).json()["llm_failure"] == "quota"


def test_bad_visitor_key_is_reported(client):
    client.next_errors = ["LLM call failed: gateway 401 : invalid API key"] * 5
    assert ask(client, KEY).json()["llm_failure"] == "key"


def test_partial_failure_is_not_reported(client):
    client.next_errors = ["LLM call failed: gateway 429 quota", None]
    assert ask(client).json()["llm_failure"] is None


def test_upload_then_ask_privately(client):
    r = client.post("/api/uploads", content=b"name,dept\nAsha,HR\n", headers={"X-Filename": "staff.csv"})
    assert r.status_code == 200, r.text
    up = r.json()
    assert up["tables"][0]["name"] == "staff" and up["expires_in_s"] > 0
    # usable by id, never listed
    assert up["id"] not in [d["name"] for d in client.get("/api/databases").json()]
    assert up["id"] not in client.get("/api/health").json()["databases"]
    assert ask(client, database=up["id"]).status_code == 200
    assert client.delete(f"/api/uploads/{up['id']}").status_code == 200
    r = ask(client, database=up["id"])
    assert r.status_code == 404 and r.json()["detail"]["code"] == "upload_expired"


def test_upload_rejections(client):
    r = client.post("/api/uploads", content=b"%PDF-1.4", headers={"X-Filename": "notes.pdf"})
    assert r.status_code == 400 and "CSV" in r.json()["detail"]["message"]
    big = b"a\n" + b"1\n" * (6 * 1024 * 1024)
    r = client.post("/api/uploads", content=big, headers={"X-Filename": "big.csv"})
    assert r.status_code == 413


def test_preview_shows_columns_and_first_rows(client):
    r = client.get("/api/databases/shop/preview?rows=3")
    assert r.status_code == 200, r.text
    tables = {t["name"]: t for t in r.json()["tables"]}
    cust = tables["customers"]
    assert cust["row_count"] == 200 and len(cust["sample"]["rows"]) == 3
    assert cust["sample"]["columns"][:2] == ["customer_id", "name"]
    assert client.get("/api/databases/nope/preview").status_code == 404


def test_preview_of_an_upload_until_it_is_deleted(client):
    up = client.post("/api/uploads", content=b"name,dept\nAsha,HR\nRavi,IT\n", headers={"X-Filename": "staff.csv"}).json()
    r = client.get(f"/api/databases/{up['id']}/preview")
    assert r.json()["tables"][0]["sample"]["rows"] == [["Asha", "HR"], ["Ravi", "IT"]]
    client.delete(f"/api/uploads/{up['id']}")
    r = client.get(f"/api/databases/{up['id']}/preview")
    assert r.status_code == 404 and r.json()["detail"]["code"] == "upload_expired"


def test_uptime_monitors_can_use_head(client):
    assert client.head("/api/health").status_code == 200
