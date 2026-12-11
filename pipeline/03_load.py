"""Load data/questions.parquet into Postgres and split it into chunks. Re-running replaces changed chunks only."""
import re, sys
from pathlib import Path
import psycopg, pyarrow.parquet as pq

DATA = Path(__file__).resolve().parent.parent / "data"
CHUNK, OVERLAP, MAX_CHUNKS = 1800, 150, 12          # characters; about 450 tokens of English
LEGACY_LINE = re.compile(r"[¼½¾]|j\{kk|ea=")

def chunk(q):
    head = f"{q['subject']} | {q['ministry']} | {'Lok Sabha' if q['house'] == 'LS' else 'Rajya Sabha'} {q['date'][:4]}"
    body = "\n".join(l for l in f"{q['question_text']}\n{q['answer_text']}".split("\n") if not LEGACY_LINE.search(l)) if q["has_text"] else ""
    body = re.sub(r"[ \t]+", " ", body).strip()
    if len(re.findall(r"\w", body)) < 40: return [head]
    out, i = [], 0
    while i < len(body) and len(out) < MAX_CHUNKS:
        j = min(i + CHUNK, len(body))
        if j < len(body):                             # end on a paragraph, sentence or word where possible
            for sep in ("\n\n", "\n", ". ", "; ", " "):
                k = body.rfind(sep, i + CHUNK // 2, j)
                if k > 0: j = k + len(sep); break
        out.append(f"{head}\n{body[i:j].strip()}")
        if j >= len(body): break
        i = max(j - OVERLAP, i + 1)
    return out

def main():
    cols = ["id", "house", "lok", "session", "qno", "type", "date", "subject", "ministry", "ministry_original", "members", "party", "schemes",
            "lang", "has_text", "legacy_font", "pdf_url", "source"]
    total = 0
    with psycopg.connect("") as db:
        db.execute("""CREATE TEMP TABLE sq (LIKE questions); CREATE TEMP TABLE st (id text, question_text text, answer_text text);
                      CREATE TEMP TABLE sc (question_id text, chunk_no int, text text)""")
        for b in pq.ParquetFile(DATA / "questions.parquet").iter_batches(5000):
            rows = b.to_pylist()
            db.execute("TRUNCATE sq, st, sc")
            with db.cursor() as cur:
                with cur.copy("COPY sq (id,house,lok,session,qno,qtype,date,subject,ministry,ministry_original,members,party,schemes,lang,has_text,legacy_font,pdf_url,source,members_text) FROM STDIN") as cp:
                    for q in rows: cp.write_row([q[c] for c in cols] + ["; ".join(q["members"])])
                with cur.copy("COPY st FROM STDIN") as cp:
                    for q in rows: cp.write_row((q["id"], q["question_text"], q["answer_text"]))
                with cur.copy("COPY sc FROM STDIN") as cp:
                    for q in rows:
                        for i, t in enumerate(chunk(q)): cp.write_row((q["id"], i, t))
            db.execute("""INSERT INTO questions SELECT * FROM sq ON CONFLICT (id) DO UPDATE SET
                (house,lok,session,qno,qtype,date,subject,ministry,ministry_original,members,members_text,party,schemes,lang,has_text,legacy_font,pdf_url,source) =
                (excluded.house,excluded.lok,excluded.session,excluded.qno,excluded.qtype,excluded.date,excluded.subject,excluded.ministry,excluded.ministry_original,
                 excluded.members,excluded.members_text,excluded.party,excluded.schemes,excluded.lang,excluded.has_text,excluded.legacy_font,excluded.pdf_url,excluded.source)""")
            # input is capped because a tsvector cannot exceed 1 MB
            db.execute("""INSERT INTO question_texts SELECT st.id, st.question_text, st.answer_text,
                  setweight(to_tsvector('english', sq.subject), 'A') || setweight(to_tsvector('simple', sq.members_text), 'B') ||
                  setweight(to_tsvector('english', left(st.question_text, 20000)), 'C') || setweight(to_tsvector('english', left(st.answer_text, 100000)), 'D')
                FROM st JOIN sq USING (id)
                ON CONFLICT (id) DO UPDATE SET (question_text, answer_text, fts) = (excluded.question_text, excluded.answer_text, excluded.fts)""")
            # drop chunks that changed or no longer exist (their embeddings go too), then add the new ones
            db.execute("""DELETE FROM chunks c USING sq WHERE c.question_id = sq.id AND NOT EXISTS
                  (SELECT 1 FROM sc WHERE sc.question_id = c.question_id AND sc.chunk_no = c.chunk_no AND sc.text = c.text)""")
            db.execute("INSERT INTO chunks SELECT * FROM sc ON CONFLICT DO NOTHING")
            db.commit(); total += len(rows); print(f"\r{total:,} questions", end="", flush=True)
        db.execute("REFRESH MATERIALIZED VIEW facets"); db.commit()
        n, chars = db.execute("SELECT count(*), sum(length(text)) FROM chunks").fetchone()
    with psycopg.connect("", autocommit=True) as db: db.execute("ANALYZE questions, question_texts, chunks")
    print(f"\n{n:,} chunks, {chars:,} characters")

if __name__ == "__main__":
    sys.exit(main())
