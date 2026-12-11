"""Everything the API and MCP server can ask the database. Parameterised SQL only, over a read-only role."""
from datetime import date
from typing import Any, Literal
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

pool = AsyncConnectionPool("", min_size=1, max_size=10, timeout=5, open=False, kwargs={"row_factory": dict_row, "autocommit": True})
House = Literal["LS", "RS"]; QType = Literal["starred", "unstarred"]; Mode = Literal["hybrid", "keyword", "semantic"]
GroupBy = Literal["year", "house", "ministry", "party", "member", "scheme", "type"]
NOTE = "Unofficial archive with automatic PDF extraction. Check figures against the official record on sansad.in."
CREDIT = ("Based on the Parliament Questions Repository by Piyush Zaware, https://parliament-questions.pages.dev (party, scheme and ministry tags are Piyush's work). "
          "Text: Lok Sabha from OpenSansad, Sammit Jain (CC BY 4.0); Rajya Sabha from anudit/rajyasabha-qa (MIT).")
PAGE = 12000

async def fetch(sql: str, args: Any = ()) -> list[dict]:
    args = [a.replace("\x00", "") if isinstance(a, str) else a for a in args]   # Postgres rejects NUL
    async with pool.connection() as c: return await (await c.execute(sql, args)).fetchall()

async def search(query=None, house=None, ministry=None, date_from: date | None = None, date_to: date | None = None, type=None, member=None,
                 party=None, scheme=None, limit=10, mode="hybrid") -> dict:
    rows = await fetch("""SELECT * FROM search_questions(%s::text,%s::text,%s::text,%s::date,%s::date,%s::text,%s::text,%s::text,%s::text,%s::int,%s::text)""",
                       (query and query[:2000], house, ministry, date_from, date_to, type, member, party, scheme, limit, mode))
    used = rows[0]["search_mode"] if rows else None
    for r in rows: del r["search_mode"], r["score"]; r["date"] = r["date"].isoformat()
    return {"results": rows, "search_mode": used, "note": NOTE, "credit": CREDIT}

async def question(id: str, page: int = 1) -> dict | None:
    rows = await fetch("""SELECT q.id, house, lok, session, qno, qtype, date, subject, ministry, ministry_original, members, party, schemes, lang, has_text, legacy_font,
        pdf_url, source, question_text, substr(answer_text, %s, %s) AS answer_text, length(answer_text) AS n FROM questions q JOIN question_texts USING (id) WHERE q.id = %s""",
        ((page - 1) * PAGE + 1, PAGE, id))
    if not rows: return None
    r = rows[0]; n = r.pop("n") or 0; r["date"] = r["date"].isoformat(); r["question_text"] = (r["question_text"] or "")[:PAGE]
    r["answer_page"], r["answer_pages"] = page, max(1, -(-n // PAGE))
    if not r["has_text"]: r["missing_text"] = "The source dataset has no readable text for this question; only its details are available."
    return r | {"note": NOTE, "credit": CREDIT}

GROUPS = {"year": ("extract(year FROM q.date)::int::text", ""), "house": ("q.house", ""), "ministry": ("q.ministry", ""), "party": ("coalesce(q.party, '(unknown)')", ""),
          "type": ("q.qtype", ""), "member": ("g.v", ", unnest(q.members) g(v)"), "scheme": ("g.v", ", unnest(q.schemes) g(v)")}

async def count(group_by="year", keywords=None, house=None, ministry=None, date_from: date | None = None, date_to: date | None = None, type=None,
                member=None, party=None, scheme=None, limit=50) -> dict:
    expr, extra = GROUPS[group_by]; cond, args = [], []
    def add(sql, v):
        if v is not None: cond.append(sql); args.append(v)
    add("q.house = %s", house); add("q.ministry ILIKE '%%' || %s || '%%'", ministry); add("q.date >= %s", date_from); add("q.date <= %s", date_to)
    add("q.qtype = %s", type); add("q.members_text ILIKE '%%' || %s || '%%'", member); add("lower(q.party) = lower(%s)", party)
    add("q.schemes && ARRAY(SELECT value FROM facets WHERE kind = 'scheme' AND value ILIKE '%%' || %s || '%%')", scheme)
    add("t.fts @@ websearch_to_tsquery('english', %s)", keywords)
    join = " JOIN question_texts t USING (id)" if keywords is not None else ""; where = " WHERE " + " AND ".join(cond) if cond else ""
    total = (await fetch(f"SELECT count(*) AS n FROM questions q{join}{where}", args))[0]["n"]
    order = "1" if group_by == "year" else "2 DESC, 1"
    rows = await fetch(f"SELECT {expr} AS value, count(*) AS questions FROM questions q{join}{extra}{where} GROUP BY 1 ORDER BY {order} LIMIT %s", [*args, min(max(limit, 1), 200)])
    notes = ["Counts are exact for the filters and keywords given."]
    if keywords: notes.append("About a third of Rajya Sabha questions (mostly 2012-2020) have no text, so keyword counts miss matches there.")
    if party or group_by == "party": notes.append("Party is unknown for many questions, especially in the Rajya Sabha before 2014.")
    if scheme or group_by == "scheme": notes.append("Scheme tags come from a keyword list and may miss some questions.")
    return {"total": total, "group_by": group_by, "groups": rows, "notes": notes}

async def filters() -> dict:
    out: dict = {"ministry": [], "party": [], "scheme": []}
    for r in await fetch("SELECT kind, value, n FROM facets ORDER BY kind, n DESC"): out[r["kind"]].append({"name": r["value"], "questions": r["n"]})
    cov = await fetch("SELECT house, count(*) AS questions, min(date)::text AS first, max(date)::text AS last FROM questions GROUP BY 1 ORDER BY 1")
    return out | {"coverage": cov}
