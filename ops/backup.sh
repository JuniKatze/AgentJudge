#!/usr/bin/env bash
set -euo pipefail

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
repo_root=$(cd -- "$script_dir/.." && pwd)

backup_dir=${1:-}
if [[ -z "$backup_dir" ]]; then
  echo "usage: ops/backup.sh ABSOLUTE_BACKUP_DIRECTORY" >&2
  exit 2
fi
if [[ "$backup_dir" != /* ]]; then
  echo "backup directory must be absolute" >&2
  exit 2
fi
exec "$repo_root/backend/.venv/bin/python" \
  "$repo_root/backend/scripts/create_backup.py" "$backup_dir"
