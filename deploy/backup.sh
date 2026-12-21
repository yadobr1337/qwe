#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
umask 077
mkdir -p backups
file="backups/vpn-$(date -u +%Y%m%dT%H%M%SZ).dump"
docker compose exec -T db pg_dump -U vpn -Fc vpn > "$file.partial"
docker compose exec -T db pg_restore --list < "$file.partial" >/dev/null
mv "$file.partial" "$file"
echo "$file"
