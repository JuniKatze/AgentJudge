#!/usr/bin/env bash
set -euo pipefail

backup_dir=${1:-}
if [[ -z "$backup_dir" ]]; then
  echo "usage: ops/backup.sh ABSOLUTE_BACKUP_DIRECTORY" >&2
  exit 2
fi
if [[ "$backup_dir" != /* ]]; then
  echo "backup directory must be absolute" >&2
  exit 2
fi
if [[ -z "${AGENTJUDGE_DB_DSN:-}" ]]; then
  echo "AGENTJUDGE_DB_DSN is required" >&2
  exit 2
fi
command -v pg_dump >/dev/null || {
  echo "pg_dump is required (PostgreSQL client tools)" >&2
  exit 2
}

install -d -m 0700 "$backup_dir"
stamp=$(date -u +%Y%m%dT%H%M%SZ)
target="$backup_dir/agentjudge-$stamp.dump"
temporary="$target.partial"
umask 077

pg_dump --dbname="$AGENTJUDGE_DB_DSN" --format=custom --no-owner --no-acl \
  --file="$temporary"
test -s "$temporary"
mv "$temporary" "$target"
(cd "$backup_dir" && sha256sum "$(basename "$target")" > "$(basename "$target").sha256")
echo "$target"
