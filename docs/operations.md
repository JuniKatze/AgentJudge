# AgentJudge operations

The operating goal is continuous, fail-closed supervision. A green process is
not enough: one replica must report `role=active`, the database must be ready,
and Pointer connectivity must be visible in **系统 → 运行状态**.

## Active/standby deployment

Run at least two identical Backend replicas against the same PostgreSQL
database. PostgreSQL elects one Pointer owner with an advisory lock. The active
replica reports HTTP 200 from `/health/ready`; standby and candidate replicas
remain live but report 503 readiness so a load balancer sends supervision writes
only to the active node. Standby nodes reject non-authentication API writes with
`code=standby_instance`.

When ownership is lost, a replica first cancels Pointer connections and in-flight
handlers. A contender waits a short fencing grace, reloads configuration,
credentials, hosts and rules from PostgreSQL, and only then opens Pointer
connections. Alert when no replica is ready for more than ten seconds, or when
more than one replica ever reports `supervisionActive=true`.

## External audit anchor

Set `AGENTJUDGE_AUDIT_ANCHOR_FILE` to an absolute path on storage independent
from PostgreSQL. The parent directory must exist and be writable only by the
AgentJudge service account. Replicate this append-only file to a second account
or WORM/object-lock storage. A path on the same database volume does not protect
against whole-volume deletion and must not be described as an external anchor.

Audit writes fail closed if the configured anchor cannot be appended. The
runtime status page reports an unconfigured anchor as a warning. Retention is
disabled without an external anchor and writes signed tombstones when it runs.

## Backup and restore drill

Create an encrypted, access-controlled backup destination, then run:

```bash
export AGENTJUDGE_DB_DSN='postgresql://.../agentjudge'
ops/backup.sh /absolute/secure/backups
```

The script writes a PostgreSQL custom-format dump atomically and a SHA-256
sidecar. Encrypt or snapshot the backup destination with infrastructure-owned
keys; do not store dumps in the repository.

At least monthly, create an empty database whose name ends in `_restore_test`
and run the destructive drill only against that database:

```bash
ops/restore-drill.sh /absolute/secure/backups/agentjudge-TIMESTAMP.dump \
  'postgresql://.../agentjudge_restore_test'
```

The drill refuses any other database name, verifies the dump checksum, restores
with `--clean --if-exists`, checks migration-owned tables, and verifies the audit
chain. Record duration and result externally, then drop the drill database.

## Retention

`AGENTJUDGE_AUDIT_RETENTION_DAYS` defines the proposed window; nothing is
deleted automatically. An administrator must inspect `/api/audit/retention` and
explicitly submit the purge confirmation. Purges are bounded to 1,000 rows per
request and require a healthy external anchor.

## Failure checks

- Database unavailable: active readiness becomes 503 and all uncertain calls
  remain fail-closed at Pointer's terminal deadline.
- Watcher unavailable or unconfigured: deterministic denials still apply; any
  call requiring probabilistic judgment is denied and queued for review.
- Pointer disconnected: the status page reports zero connected hosts and no
  supervision event is represented as delivered.
- Anchor unavailable: audit persistence rolls back, so an allow cannot be
  presented as safely audited.
- Active process terminated: a standby reloads database truth and takes over;
  verify exactly one active readiness response after the fencing grace.
