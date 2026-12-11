-- Run as the postgres superuser, inside the parliament database.
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS plpython3u;

-- Text -> embedding, via the model server on this machine (app/embedder.py).
CREATE OR REPLACE FUNCTION public.embed_query(q text) RETURNS text
LANGUAGE plpython3u STABLE STRICT AS $$
import json, urllib.request
req = urllib.request.Request("http://127.0.0.1:8601/embed", json.dumps({"texts": [q[:2000]]}).encode(), {"Content-Type": "application/json"})
with urllib.request.urlopen(req, timeout=3) as r:
    return json.dumps(json.load(r)["embeddings"][0])
$$;

REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT CREATE, USAGE ON SCHEMA public TO parliament;
GRANT USAGE ON SCHEMA public TO pq_app;
ALTER ROLE pq_app SET statement_timeout = '5s';
ALTER ROLE pq_app SET default_transaction_read_only = on;
