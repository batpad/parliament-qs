#!/bin/bash
# One-time setup on Debian, without Docker. Needs sudo; safe to re-run:  sudo bash /srv/parliament-qs/deploy/setup.sh
# Everything after this runs as the parliament user, without sudo (see README).
# Uses the running Postgres if there is one (only adds a database to it), otherwise installs Debian's.
# With several clusters, choose one:  sudo PQ_PG=17/main bash /srv/parliament-qs/deploy/setup.sh
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }
SRC=$(cd "$(dirname "$0")/.." && pwd); DIR=/srv/parliament-qs; DB=parliament
[ "$SRC" = "$DIR" ] || { echo "clone the repository to $DIR and run setup from there"; exit 1; }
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
apt-get install -y -q --no-upgrade "postgresql-$VER-pgvector" "postgresql-plpython3-$VER" python3-venv git curl
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' || { echo "Python 3.11+ needed"; exit 1; }
for p in 8600 8601; do
  if ss -Hltn "sport = :$p" | grep -q . && ! systemctl is-active -q pq-api pq-embedder; then echo "port $p is already in use"; exit 1; fi
done

say "Users and files"
# parliament owns the code and data and runs the scripts; pq_app only runs the services, and can't change either
if ! id parliament >/dev/null 2>&1; then useradd --system --user-group --create-home --home-dir /home/parliament --shell /bin/bash parliament
elif [ "$(getent passwd parliament | cut -d: -f6,7)" != /home/parliament:/bin/bash ]; then usermod -d /home/parliament -s /bin/bash parliament; fi
install -d -o parliament -g parliament -m 750 /home/parliament
id pq_app >/dev/null 2>&1 || useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin pq_app
mkdir -p $DIR/data $DIR/models
chown -R parliament:parliament $DIR; chmod 755 $DIR
printf 'PGHOST=/var/run/postgresql\nPGPORT=%s\nPGDATABASE=%s\nPYTHONPATH=%s\nHF_HOME=%s/data/hf\nPYTHONDONTWRITEBYTECODE=1\n' "$PORT" "$DB" "$DIR" "$DIR" > /etc/parliament-qs.env
# the only thing parliament may do as root: restart its own services
echo 'parliament ALL=(root) NOPASSWD: /usr/bin/systemctl restart pq-embedder pq-api' > /etc/sudoers.d/.parliament-qs.new
chmod 440 /etc/sudoers.d/.parliament-qs.new
visudo -qcf /etc/sudoers.d/.parliament-qs.new && mv /etc/sudoers.d/.parliament-qs.new /etc/sudoers.d/parliament-qs

say "Database"
su_psql() { sudo -u postgres psql -qX -p "$PORT" -v ON_ERROR_STOP=1 "$@"; }
cd /
for u in parliament pq_app; do su_psql -tc "SELECT 1 FROM pg_roles WHERE rolname='$u'" | grep -q 1 || su_psql -c "CREATE ROLE $u LOGIN"; done
su_psql -tc "SELECT 1 FROM pg_database WHERE datname='$DB'" | grep -q 1 || su_psql -c "CREATE DATABASE $DB OWNER parliament ENCODING 'UTF8' TEMPLATE template0"
su_psql -d $DB < $DIR/db/admin.sql

say "Python, model (2.3 GB the first time), tables, services"
cp $DIR/deploy/pq-*.service /etc/systemd/system/; systemctl daemon-reload
systemctl enable -q pq-embedder pq-api
sudo -H -u parliament $DIR/deploy/update.sh || { journalctl -n 30 --no-pager -u pq-embedder -u pq-api; exit 1; }
su_psql -d $DB -tc "SELECT 'embedding from inside Postgres works: ' || (vector_dims(embed_query('hello')::vector) = 1024)"
say "Done. Next: load the data (README, step 2)"
