-- Test stand-in for embed_query(): same word-hash vectors as app/embedder.py with EMBEDDER_FAKE=1.
CREATE EXTENSION IF NOT EXISTS vector; CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE OR REPLACE FUNCTION public.embed_query(q text) RETURNS text LANGUAGE sql STABLE STRICT AS $$
  SELECT '[' || string_agg((coalesce(n, 0) + CASE WHEN i = 0 THEN 0.001 ELSE 0 END)::text, ',' ORDER BY i) || ']' FROM generate_series(0, 1023) i LEFT JOIN
    (SELECT ('x' || right(md5(w[1]), 3))::bit(12)::int % 1024 AS h, count(*) AS n FROM regexp_matches(lower(q), '\w{3,}', 'g') w GROUP BY 1) x ON h = i
$$;
