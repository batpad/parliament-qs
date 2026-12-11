"""Needs the sample database and fake embedder running (see README, 'Tests'). App connects as pq_app."""
import asyncio, os
import psycopg, pytest
from fastapi.testclient import TestClient
os.environ["PGUSER"] = "pq_app"
from app.api import app

@pytest.fixture(scope="module")
def c():
    with TestClient(app) as c: yield c

def mcp(c, method, params):
    r = c.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, headers={"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-06-18"})
    assert r.status_code == 200, r.text
    return r.json()["result"]

def test_home(c):
    r = c.get("/"); assert r.status_code == 200 and "text/html" in r.headers["content-type"] and "/mcp" in r.text

def test_search(c):
    r = c.get("/search", params={"q": "naval systems DRDO"}).json()
    assert r["search_mode"] == "hybrid" and r["results"][0]["id"] == "LS16-S10-STARRED-360"

@pytest.mark.parametrize("mode", ["hybrid", "keyword", "semantic"])
def test_modes(c, mode):
    assert c.get("/search", params={"q": "banks", "mode": mode}).json()["results"]

def test_filters_apply(c):
    for k, v, f in [("house", "RS", lambda r: r["house"] == "RS"), ("ministry", "defence", lambda r: "Defence" in r["ministry"]), ("party", "bjp", lambda r: r["party"] == "BJP"),
                    ("date_from", "2020-01-01", lambda r: r["date"] >= "2020"), ("date_to", "2005-01-01", lambda r: r["date"] <= "2005-01-01"), ("type", "starred", lambda r: r["qtype"] == "starred"),
                    ("member", "jayadevan", lambda r: any("JAYADEVAN" in m.upper() for m in r["members"]))]:
        for q in ("government policy", None):
            rows = c.get("/search", params={k: v, "limit": 20} | ({"q": q} if q else {})).json()["results"]
            assert rows and all(f(r) for r in rows), (k, q)
    s = next(x["name"] for x in c.get("/filters").json()["scheme"])
    rows = c.get("/search", params={"scheme": s}).json()["results"]; assert rows and all(s in r["schemes"] for r in rows)

def test_unknown_filter_is_empty(c): assert c.get("/search", params={"q": "x", "ministry": "nonsense"}).json()["results"] == []

@pytest.mark.parametrize("q", ["'; DROP TABLE questions; --", "\"unclosed", "!!! ((", "%%", "किसान", "a\u0000b", "of the"])
def test_odd_queries(c, q): assert c.get("/search", params={"q": q}).status_code in (200, 422)

def test_question(c):
    r = c.get("/questions/LS16-S10-STARRED-360").json(); assert "Torpedo" in r["answer_text"] and r["pdf_url"].startswith("https://sansad.in")
    r = c.get("/questions/RS-214398").json(); assert not r["has_text"] and "missing_text" in r
    assert c.get("/questions/nope").status_code == 404

def test_paging(c):
    with psycopg.connect("") as db: id, n = db.execute("SELECT id, length(answer_text) FROM question_texts ORDER BY 2 DESC NULLS LAST LIMIT 1").fetchone()
    first = c.get(f"/questions/{id}").json(); assert first["answer_pages"] > 1
    assert sum(len(c.get(f"/questions/{id}", params={"page": p}).json()["answer_text"]) for p in range(1, first["answer_pages"] + 1)) == n

@pytest.mark.parametrize("g", ["year", "house", "ministry", "party", "member", "scheme", "type"])
def test_stats(c, g):
    r = c.get("/stats", params={"group_by": g, "keywords": "bank"}).json(); assert r["groups"] and r["total"] > 0

def test_stats_total(c): r = c.get("/stats", params={"group_by": "house"}).json(); assert r["total"] == 600 == sum(x["questions"] for x in r["groups"])
def test_validation(c):
    for p in ("/search?limit=999", "/search?date_from=oops", "/stats?group_by=evil"): assert c.get(p).status_code == 422

def test_mcp(c):
    assert {t["name"] for t in mcp(c, "tools/list", {})["tools"]} == {"search_questions", "get_question", "count_questions", "list_filters"}
    r = mcp(c, "tools/call", {"name": "search_questions", "arguments": {"query": "naval systems DRDO", "house": "LS", "date_from": "2016-01-01"}})
    assert not r.get("isError") and "LS16-S10-STARRED-360" in r["content"][0]["text"]
    r = mcp(c, "tools/call", {"name": "get_question", "arguments": {"id": "nope"}}); assert r["isError"] and "search_questions" in r["content"][0]["text"]
    for n, a in (("count_questions", {"group_by": "year"}), ("list_filters", {})): assert not mcp(c, "tools/call", {"name": n, "arguments": a}).get("isError")

def test_read_only():
    with psycopg.connect("", autocommit=True) as db:
        assert db.execute("SHOW statement_timeout").fetchone()[0] == "5s"
        db.execute("SET default_transaction_read_only = off")
        for sql in ("DELETE FROM questions", "CREATE TABLE x (i int)", "UPDATE question_texts SET answer_text = ''"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege): db.execute(sql)
