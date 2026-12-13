#!/usr/bin/env bash
set -eu
OUT="guest_info_$(date -u +%Y%m%dT%H%M%SZ).txt"
{
  echo "UTC: $(date -u +%FT%TZ)"
  echo '=== OS ==='; cat /etc/os-release
  echo '=== CPU ==='; lscpu
  echo '=== RAM ==='; free -h
  echo '=== DISKS ==='; lsblk; df -h /
  echo '=== KERNEL ==='; uname -a
  echo '=== NETWORK ==='; ip -br addr || true
  echo '=== MYSQL CLIENT ==='; mysql --version || true
  echo '=== POSTGRES CLIENT ==='; psql --version || true
  echo '=== MYSQL SERVER STATUS ==='; systemctl status mysql --no-pager || systemctl status mysqld --no-pager || true
  echo '=== POSTGRES SERVER STATUS ==='; systemctl status postgresql --no-pager || systemctl status postgresql-17 --no-pager || true
} > "$OUT" 2>&1
printf 'Saved %s\n' "$OUT"
