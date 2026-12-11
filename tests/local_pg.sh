#!/bin/sh
# Throwaway Postgres for tests (macOS, Postgres.app). Usage: tests/local_pg.sh <empty-dir>; separate from any Postgres you already run.
set -eu
B=${PGBIN:-/Applications/Postgres.app/Contents/Versions/latest/bin}; R=$(cd "$(dirname "$0")/.." && pwd); D=$1
"$B/initdb" -D "$D/pg" -U postgres -A trust >/dev/null
"$B/pg_ctl" -D "$D/pg" -o "-p 55432 -k /tmp -c listen_addresses=" -l "$D/log" -w start
export PGHOST=/tmp PGPORT=55432
"$B/psql" -qU postgres -c "CREATE ROLE parliament LOGIN" -c "CREATE ROLE pq_app LOGIN" -c "CREATE DATABASE parliament OWNER parliament"
"$B/psql" -qU postgres -d parliament -v ON_ERROR_STOP=1 -f "$R/tests/fake_embed.sql"
sed "/^CREATE EXTENSION/d;/^CREATE OR REPLACE FUNCTION/,/^\$\$;/d" "$R/db/admin.sql" | "$B/psql" -qU postgres -d parliament -v ON_ERROR_STOP=1
for f in schema search; do "$B/psql" -qU parliament -d parliament -v ON_ERROR_STOP=1 -f "$R/db/$f.sql"; done
