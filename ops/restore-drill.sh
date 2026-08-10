#!/usr/bin/env bash
set -euo pipefail

backup=${1:-}
target_dsn=${2:-}
if [[ -z "$backup" || -z "$target_dsn" ]]; then
  echo "usage: ops/restore-drill.sh BACKUP.dump postgresql://.../NAME_restore_test" >&2
  exit 2
fi
case "$target_dsn" in
  */*_restore_test) ;;
  *) echo "refusing restore: target database name must end in _restore_test" >&2; exit 2 ;;
esac
test -f "$backup"
test -f "$backup.sha256"
command -v pg_restore >/dev/null || {
  echo "pg_restore is required (PostgreSQL client tools)" >&2
  exit 2
}

(cd "$(dirname "$backup")" && sha256sum --check "$(basename "$backup").sha256")
pg_restore --dbname="$target_dsn" --clean --if-exists --no-owner --no-acl "$backup"
AGENTJUDGE_DB_DSN="$target_dsn" backend/.venv/bin/python backend/scripts/verify_restore.py
