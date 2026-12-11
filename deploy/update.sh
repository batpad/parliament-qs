#!/bin/bash
# Apply the current code. As the parliament user, no sudo needed:  git pull && deploy/update.sh
set -euo pipefail
cd "$(dirname "$0")/.."
[ "$(id -un)" = parliament ] || { echo "run as the parliament user:  sudo -iu parliament"; exit 1; }
set -a; . /etc/parliament-qs.env; set +a
[ -x .venv/bin/python ] || python3 -m venv .venv
.venv/bin/pip install -q --require-hashes -r requirements.txt
./run app/embedder.py      # download the model, if it isn't there yet
for f in schema search; do psql -qX -v ON_ERROR_STOP=1 -o /dev/null -f db/$f.sql; done
sudo -n /usr/bin/systemctl restart pq-embedder pq-api      # allowed by /etc/sudoers.d/parliament-qs
for _ in $(seq 60); do
  if curl -sf localhost:8601/health >/dev/null && curl -sf localhost:8600/health >/dev/null; then echo "services are up"; exit 0; fi
  sleep 2
done
echo "services did not start; see:  sudo journalctl -u pq-embedder -u pq-api"; exit 1
