#!/bin/sh
# Read-only look at the server. Paste the output back.
cat /etc/debian_version; uname -m; nproc; lscpu | grep -E 'Model name'; lscpu | grep -oE 'avx2|avx512f|avx512_vnni' | sort -u
free -h; df -h / /var /home /opt; python3 --version
psql --version; pg_lsclusters; apt-cache policy postgresql | head -4
for p in $(apt-cache search --names-only 'pgvector|postgresql-plpython3' | cut -d' ' -f1); do apt-cache policy "$p" | head -3; done
command -v nginx caddy apache2 certbot; ss -ltn
