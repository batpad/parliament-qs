-- Run as role parliament.  SELECT * FROM search_questions('metro pune', p_from => '2020-01-01');
SELECT '[1]'::vector;  -- loads pgvector, so that its hnsw.* settings exist below
CREATE OR REPLACE FUNCTION search_questions(
  q text DEFAULT NULL, p_house text DEFAULT NULL, p_ministry text DEFAULT NULL, p_from date DEFAULT NULL, p_to date DEFAULT NULL,
  p_type text DEFAULT NULL, p_member text DEFAULT NULL, p_party text DEFAULT NULL, p_scheme text DEFAULT NULL,
  p_limit int DEFAULT 10, p_mode text DEFAULT 'hybrid')
RETURNS TABLE (id text, house text, date date, qtype text, qno int, subject text, ministry text, members text[], party text,
               schemes text[], has_text boolean, pdf_url text, snippet text, score float8, search_mode text)
LANGUAGE plpgsql STABLE SET search_path = public, pg_temp
SET hnsw.ef_search = 200 SET hnsw.iterative_scan = 'relaxed_order' AS $fn$
#variable_conflict use_column
DECLARE
  filt CONSTANT text := $f$ ($2::text IS NULL OR qs.house = $2) AND ($3::text[] IS NULL OR qs.ministry = ANY($3))
    AND ($4::date IS NULL OR qs.date >= $4) AND ($5::date IS NULL OR qs.date <= $5) AND ($6::text IS NULL OR qs.qtype = $6)
    AND ($7::text IS NULL OR qs.members_text ILIKE '%'||$7||'%') AND ($8::text IS NULL OR qs.party = $8)
    AND ($9::text IS NULL OR qs.schemes @> ARRAY[$9]) $f$;
  v_min text[]; v_party text := p_party; v_scheme text := p_scheme; v_house text := upper(p_house); v_type text := lower(p_type);
  qv halfvec(1024); mode text := p_mode; n int; sem text; kw text; lim int := least(greatest(p_limit, 1), 50);
BEGIN
  IF p_mode NOT IN ('hybrid','keyword','semantic') THEN RAISE EXCEPTION 'p_mode must be hybrid, keyword or semantic'; END IF;
  -- filter names are matched loosely (case-insensitive, partial for ministries)
  IF p_ministry IS NOT NULL THEN v_min := ARRAY(SELECT value FROM facets WHERE kind='ministry' AND value ILIKE '%'||p_ministry||'%'); END IF;
  IF p_party IS NOT NULL THEN v_party := coalesce((SELECT value FROM facets WHERE kind='party' AND lower(value)=lower(p_party) ORDER BY n DESC LIMIT 1), p_party); END IF;
  IF p_scheme IS NOT NULL THEN v_scheme := coalesce((SELECT value FROM facets WHERE kind='scheme' AND value ILIKE '%'||p_scheme||'%' ORDER BY lower(value)=lower(p_scheme) DESC, n DESC LIMIT 1), p_scheme); END IF;

  IF coalesce(trim(q), '') = '' THEN   -- no query: newest questions matching the filters
    RETURN QUERY EXECUTE 'SELECT qs.id, qs.house, qs.date, qs.qtype, qs.qno, qs.subject, qs.ministry, qs.members, qs.party, qs.schemes, qs.has_text,
        qs.pdf_url, left(nullif(t.question_text, ''''), 500), 0::float8, ''newest''::text
      FROM questions qs JOIN question_texts t USING (id) WHERE ' || filt || ' ORDER BY qs.date DESC, qs.id LIMIT $10'
      USING q, v_house, v_min, p_from, p_to, v_type, p_member, v_party, v_scheme, lim;
    RETURN;
  END IF;

  IF mode <> 'keyword' THEN
    BEGIN qv := embed_query(q)::halfvec(1024);
    EXCEPTION WHEN external_routine_exception OR others THEN mode := 'keyword (semantic search unavailable)'; END;
  END IF;

  sem := 'SELECT NULL::text AS id, NULL::int AS chunk_no, NULL::bigint AS r WHERE false';
  IF qv IS NOT NULL THEN
    EXECUTE 'SELECT count(*) FROM (SELECT 1 FROM questions qs WHERE ' || filt || ' LIMIT 20001) x'
      INTO n USING q, v_house, v_min, p_from, p_to, v_type, p_member, v_party, v_scheme;
    IF n <= 20000 THEN  -- narrow filter: compare every candidate exactly ("+ 0" keeps the planner off the vector index)
      sem := 'WITH f AS MATERIALIZED (SELECT qs.id FROM questions qs WHERE ' || filt || ')
        SELECT e.question_id AS id, e.chunk_no, (e.embedding <=> $11) + 0 AS d FROM f JOIN embeddings e ON e.question_id = f.id ORDER BY 3 LIMIT 300';
    ELSE
      sem := 'SELECT e.question_id AS id, e.chunk_no, e.embedding <=> $11 AS d FROM embeddings e JOIN questions qs ON qs.id = e.question_id
        WHERE ' || filt || ' ORDER BY e.embedding <=> $11 LIMIT 300';
    END IF;
    sem := 'SELECT id, chunk_no, row_number() OVER (ORDER BY d) AS r FROM (SELECT DISTINCT ON (id) id, chunk_no, d FROM (' || sem || ') a ORDER BY id, d) b ORDER BY d LIMIT 100';
  END IF;

  kw := 'SELECT NULL::text AS id, NULL::bigint AS r WHERE false';
  IF mode <> 'semantic' THEN  -- rank at most 3000 matches, so very common words stay fast
    kw := 'SELECT id, row_number() OVER (ORDER BY s DESC, id) AS r FROM (SELECT t.id, ts_rank_cd(t.fts, websearch_to_tsquery(''english'', $1)) AS s
        FROM question_texts t JOIN (SELECT qs.id FROM questions qs JOIN question_texts t2 USING (id) WHERE t2.fts @@ websearch_to_tsquery(''english'', $1) AND '
        || filt || ' ORDER BY qs.date DESC LIMIT 3000) m USING (id)) z ORDER BY s DESC, id LIMIT 100';
  END IF;

  RETURN QUERY EXECUTE 'WITH sem AS MATERIALIZED (' || sem || '), kw AS MATERIALIZED (' || kw || '),
    fused AS (SELECT id, max(chunk_no) AS chunk_no, sum(1.0/(60 + r))::float8 AS s
              FROM (SELECT id, chunk_no, r FROM sem UNION ALL SELECT id, NULL, r FROM kw) u GROUP BY id ORDER BY 3 DESC, 1 LIMIT $10)
    SELECT qs.id, qs.house, qs.date, qs.qtype, qs.qno, qs.subject, qs.ministry, qs.members, qs.party, qs.schemes, qs.has_text, qs.pdf_url,
      left(coalesce(c.text, nullif(t.answer_text, ''''), t.question_text), 700), fused.s, $12::text
    FROM fused JOIN questions qs USING (id) JOIN question_texts t USING (id)
    LEFT JOIN chunks c ON c.question_id = fused.id AND c.chunk_no = fused.chunk_no ORDER BY fused.s DESC, qs.id'
    USING q, v_house, v_min, p_from, p_to, v_type, p_member, v_party, v_scheme, lim, qv, mode;
END $fn$;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO pq_app;
