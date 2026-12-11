-- Run as role parliament. Metadata and long text are kept apart so filtering stays fast.
CREATE TABLE IF NOT EXISTS questions (
  id text PRIMARY KEY, house text NOT NULL, lok int, session int, qno int, qtype text, date date NOT NULL,
  subject text NOT NULL, ministry text, ministry_original text, members text[] NOT NULL, members_text text NOT NULL,
  party text, schemes text[] NOT NULL, lang text, has_text boolean NOT NULL, legacy_font boolean NOT NULL, pdf_url text, source text NOT NULL
);
CREATE TABLE IF NOT EXISTS question_texts (
  id text PRIMARY KEY REFERENCES questions ON DELETE CASCADE, question_text text, answer_text text, fts tsvector NOT NULL
);
CREATE TABLE IF NOT EXISTS chunks (
  question_id text REFERENCES questions ON DELETE CASCADE, chunk_no int, text text NOT NULL, PRIMARY KEY (question_id, chunk_no)
);
CREATE TABLE IF NOT EXISTS embeddings (
  question_id text, chunk_no int, embedding halfvec(1024) NOT NULL, PRIMARY KEY (question_id, chunk_no),
  FOREIGN KEY (question_id, chunk_no) REFERENCES chunks ON DELETE CASCADE
);
ALTER TABLE embeddings ALTER COLUMN embedding SET STORAGE PLAIN;  -- keep vectors inline: faster scans
CREATE MATERIALIZED VIEW IF NOT EXISTS facets AS
  SELECT 'ministry' AS kind, ministry AS value, count(*) AS n FROM questions WHERE ministry <> '' GROUP BY 2
  UNION ALL SELECT 'party', party, count(*) FROM questions WHERE party IS NOT NULL GROUP BY 2
  UNION ALL SELECT 'scheme', s, count(*) FROM questions, unnest(schemes) s GROUP BY 2;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO pq_app;
