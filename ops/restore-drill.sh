#!/usr/bin/env bash
set -euo pipefail

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
repo_root=$(cd -- "$script_dir/.." && pwd)

backup=${1:-}
target_dsn=${2:-}
mode=${3:-}
if [[ -z "$backup" || -z "$target_dsn" ]]; then
  echo "usage: ops/restore-drill.sh BACKUP.dump postgresql://.../NAME_restore_test [--require-drill-fixture]" >&2
  exit 2
fi
case "$target_dsn" in
  */*_restore_test) ;;
  *) echo "refusing restore: target database name must end in _restore_test" >&2; exit 2 ;;
esac
test -f "$backup"
anchor="$backup.anchor"
manifest="$backup.manifest.json"
checksum="$backup.bundle.sha256"
test -f "$anchor"
test -f "$manifest"
test -f "$checksum"
if [[ -n "$mode" && "$mode" != "--require-drill-fixture" ]]; then
  echo "unknown restore drill mode: $mode" >&2
  exit 2
fi
(cd "$(dirname "$backup")" && sha256sum --check "$(basename "$checksum")")
if [[ -n "${AGENTJUDGE_PG_DUMP_CONTAINER:-}" ]]; then
  docker exec -i "$AGENTJUDGE_PG_DUMP_CONTAINER" pg_restore \
    --dbname="$target_dsn" --clean --if-exists --no-owner --no-acl < "$backup"
else
  command -v pg_restore >/dev/null || {
    echo "pg_restore is required (PostgreSQL client tools)" >&2
    exit 2
  }
  pg_restore --dbname="$target_dsn" --clean --if-exists --no-owner --no-acl "$backup"
fi
verify_args=("$manifest")
if [[ -n "$mode" ]]; then
  verify_args+=("$mode")
fi
AGENTJUDGE_DB_DSN="$target_dsn" \
AGENTJUDGE_AUDIT_ANCHOR_FILE="$anchor" \
  "$repo_root/backend/.venv/bin/python" \
  "$repo_root/backend/scripts/verify_restore.py" "${verify_args[@]}"
