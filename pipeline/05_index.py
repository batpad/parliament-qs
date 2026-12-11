"""Build the search indexes after loading and embedding. Re-running skips the ones that exist."""
import os, time
import psycopg

INDEXES = {
    "questions_date": "ON questions (date DESC, id)", "questions_ministry": "ON questions (ministry, date)", "questions_party": "ON questions (party)",
    "questions_schemes": "ON questions USING gin (schemes)", "questions_members": "ON questions USING gin (members_text gin_trgm_ops)",
    "texts_fts": "ON question_texts USING gin (fts)",
    "embeddings_hnsw": "ON embeddings USING hnsw (embedding halfvec_cosine_ops)",
}
with psycopg.connect("", autocommit=True) as db:
    missing = db.execute("SELECT count(*) FROM chunks c LEFT JOIN embeddings e USING (question_id, chunk_no) WHERE e.question_id IS NULL").fetchone()[0]
    if missing: print(f"warning: {missing:,} chunks have no embedding yet")
    db.execute(f"SET maintenance_work_mem = '{os.environ.get('PQ_INDEX_MEM', '6GB')}'")
    db.execute(f"SET max_parallel_maintenance_workers = {int(os.environ.get('PQ_INDEX_WORKERS', 3))}")
    for name, spec in INDEXES.items():
        t = time.time(); print(name, end=" ", flush=True)
        db.execute(f"CREATE INDEX IF NOT EXISTS {name} {spec}"); print(f"{time.time() - t:.0f}s")
    db.execute("REFRESH MATERIALIZED VIEW facets"); db.execute("VACUUM ANALYZE questions, question_texts, chunks, embeddings, facets")
