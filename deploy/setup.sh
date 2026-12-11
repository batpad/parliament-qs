#!/bin/bash
# Set everything up on Debian, without Docker. Safe to re-run:  sudo bash deploy/setup.sh
# Uses the running Postgres if there is one (only adds a database to it), otherwise installs Debian's.
# With several clusters, choose one:  sudo PQ_PG=17/main bash deploy/setup.sh
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }
SRC=$(cd "$(dirname "$0")/.." && pwd); DIR=/opt/parliament-qs; DB=parliament
# NEEDRESTART_MODE=l: list, never restart, other services on this machine
export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l
say() { printf '\n== %s\n' "$*"; }

say "Postgres"
apt-get update -qq
command -v pg_lsclusters >/dev/null && [ -n "$(pg_lsclusters -h)" ] || apt-get install -y -q postgresql
if [ -n "${PQ_PG:-}" ]; then VER=${PQ_PG%/*}; NAME=${PQ_PG#*/}
elif [ "$(pg_lsclusters -h | wc -l)" = 1 ]; then read -r VER NAME _ < <(pg_lsclusters -h)
else pg_lsclusters; echo "Several clusters: set PQ_PG=VERSION/NAME"; exit 1; fi
PORT=$(pg_lsclusters -h | awk -v v="$VER" -v n="$NAME" '$1==v && $2==n {print $3}')
[ -n "$PORT" ] || { echo "no cluster $VER/$NAME"; exit 1; }
V=$(apt-cache policy "postgresql-$VER-pgvector" | awk '/Candidate:/ {print $2}')
if [ -z "$V" ] || [ "$V" = "(none)" ] || dpkg --compare-versions "$V" lt 0.8.0; then
  echo "Need pgvector 0.8 or later for Postgres $VER; apt offers '${V:-none}'. Add the official PostgreSQL repository, then re-run:"
  echo "  sudo apt install -y postgresql-common && sudo /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh"; exit 1
fi
# --no-upgrade: leave already installed packages (Postgres included) at their current version
apt-get install -y -q --no-upgrade "postgresql-$VER-pgvector" "postgresql-plpython3-$VER" python3-venv rsync curl
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' || { echo "Python 3.11+ needed"; exit 1; }
for p in 8600 8601; do
  if ss -Hltn "sport = :$p" | grep -q . && ! systemctl is-active -q pq-api pq-embedder; then echo "port $p is already in use"; exit 1; fi
done

say "Users, files, Python"
for u in pq pq_app; do id "$u" >/dev/null 2>&1 || useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin "$u"; done
mkdir -p $DIR/data $DIR/models
[ "$SRC" = "$DIR" ] || rsync -a --delete --exclude /data --exclude /models --exclude /.venv --exclude .git "$SRC/" $DIR/
chown -R root:root $DIR; chown -R pq:pq $DIR/data $DIR/models; chmod 755 $DIR
[ -x $DIR/.venv/bin/python ] || python3 -m venv $DIR/.venv
$DIR/.venv/bin/pip install -q --require-hashes -r $DIR/requirements.txt
printf 'PGHOST=/var/run/postgresql\nPGPORT=%s\nPGDATABASE=%s\nPYTHONPATH=%s\nHF_HOME=%s/data/hf\nPYTHONDONTWRITEBYTECODE=1\n' "$PORT" "$DB" "$DIR" "$DIR" > /etc/parliament-qs.env
cat > /usr/local/bin/pq-run <<'R'
#!/bin/bash
# Run a project script as the pq user:  sudo -E pq-run pipeline/03_load.py
cd /opt/parliament-qs && exec sudo -u pq --preserve-env=DEEPINFRA_API_KEY,PQ_INDEX_MEM,PQ_INDEX_WORKERS env $(cat /etc/parliament-qs.env) .venv/bin/python -u "$@"
R
chmod 755 /usr/local/bin/pq-run

say "Model (2.3 GB the first time)"
pq-run app/embedder.py

say "Database"
su_psql() { sudo -u postgres psql -qX -p "$PORT" -v ON_ERROR_STOP=1 "$@"; }
cd /
for u in pq pq_app; do su_psql -tc "SELECT 1 FROM pg_roles WHERE rolname='$u'" | grep -q 1 || su_psql -c "CREATE ROLE $u LOGIN"; done
su_psql -tc "SELECT 1 FROM pg_database WHERE datname='$DB'" | grep -q 1 || su_psql -c "CREATE DATABASE $DB OWNER pq ENCODING 'UTF8' TEMPLATE template0"
su_psql -d $DB < $DIR/db/admin.sql
for f in schema search; do sudo -u pq psql -qX -p "$PORT" -d $DB -v ON_ERROR_STOP=1 -o /dev/null < $DIR/db/$f.sql; done

say "Services"
cp $DIR/deploy/pq-*.service /etc/systemd/system/; systemctl daemon-reload
systemctl enable -q pq-embedder pq-api; systemctl restart pq-embedder pq-api
for _ in $(seq 60); do curl -sf localhost:8601/health >/dev/null && curl -sf localhost:8600/health >/dev/null && ok=1 && break; sleep 2; done
[ "${ok:-}" = 1 ] || { echo "services did not start:"; journalctl -n 30 --no-pager -u pq-embedder -u pq-api; exit 1; }
su_psql -d $DB -tc "SELECT 'embedding from inside Postgres works: ' || (vector_dims(embed_query('hello')::vector) = 1024)"
say "Done. Next: load the data (README, step 2)"
