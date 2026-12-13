#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
if [[ $EUID -eq 0 ]]; then echo 'Run as your normal user, not root.' >&2; exit 1; fi
sudo apt update
sudo apt install -y mysql-server postgresql python3-venv python3-pip
sudo systemctl enable --now mysql postgresql
if [[ ! -f .bench_env ]]; then
  printf 'export BENCH_PASS=%s\n' "$(openssl rand -hex 20)" > .bench_env
  chmod 600 .bench_env
fi
# shellcheck disable=SC1091
source .bench_env
sudo mysql <<SQL
CREATE DATABASE IF NOT EXISTS seng533;
CREATE USER IF NOT EXISTS 'bench'@'localhost' IDENTIFIED BY '$BENCH_PASS';
ALTER USER 'bench'@'localhost' IDENTIFIED BY '$BENCH_PASS';
GRANT ALL PRIVILEGES ON seng533.* TO 'bench'@'localhost';
SQL
sudo -u postgres psql -v ON_ERROR_STOP=1 -v pass="$BENCH_PASS" <<'SQL'
SELECT format('CREATE ROLE bench LOGIN PASSWORD %L', :'pass')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname='bench') \gexec
SELECT format('ALTER ROLE bench WITH LOGIN PASSWORD %L', :'pass') \gexec
SQL
if ! sudo -u postgres psql -tAc "SELECT 1 FROM pg_database WHERE datname='seng533'" | grep -qx 1; then
  sudo -u postgres createdb -O bench seng533
fi
sudo -u postgres psql -d seng533 -c 'ALTER SCHEMA public OWNER TO bench;'
python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt
mysql --version
sudo -u postgres psql -tAc 'SELECT version();' | head -c 150; echo
printf '\nSetup complete. Next:\n  source .bench_env\n  .venv/bin/python benchmark.py load --rows 100000\n'
