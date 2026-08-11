"""Create a quiescent database and external-anchor backup bundle."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from audit.store import AuditStore
from scripts.backup_state import capture_drill_fixture, capture_state
from store.pg import RuntimeLease, close_pool, get_pool


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _fsync_path(path: Path) -> None:
    with path.open("rb") as stream:
        os.fsync(stream.fileno())


def _fsync_directory(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _durable_text(path: Path, content: str) -> None:
    temporary = path.with_name(f".{path.name}.{os.getpid()}.partial")
    try:
        with temporary.open("x", encoding="utf-8") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        _fsync_directory(path.parent)
    finally:
        temporary.unlink(missing_ok=True)


def _pg_dump(dsn: str, target: Path) -> None:
    container = os.environ.get("AGENTJUDGE_PG_DUMP_CONTAINER", "").strip()
    if container:
        command = [
            "docker", "exec", container, "pg_dump", f"--dbname={dsn}",
            "--format=custom", "--no-owner", "--no-acl",
        ]
    else:
        executable = shutil.which("pg_dump")
        if not executable:
            raise RuntimeError(
                "pg_dump is required; for a containerized database set "
                "AGENTJUDGE_PG_DUMP_CONTAINER"
            )
        command = [
            executable, f"--dbname={dsn}", "--format=custom", "--no-owner",
            "--no-acl",
        ]
    with target.open("xb") as stream:
        completed = subprocess.run(command, stdout=stream, stderr=subprocess.PIPE)
        stream.flush()
        os.fsync(stream.fileno())
    if completed.returncode != 0:
        target.unlink(missing_ok=True)
        detail = completed.stderr.decode("utf-8", errors="replace")[-800:]
        raise RuntimeError("pg_dump failed: " + detail)


async def create_bundle(backup_dir: Path) -> Path:
    dsn = os.environ.get("AGENTJUDGE_DB_DSN", "").strip()
    anchor_value = os.environ.get("AGENTJUDGE_AUDIT_ANCHOR_FILE", "").strip()
    if not dsn:
        raise RuntimeError("AGENTJUDGE_DB_DSN is required")
    if not anchor_value:
        raise RuntimeError("AGENTJUDGE_AUDIT_ANCHOR_FILE is required")
    anchor = Path(anchor_value).expanduser()
    if not anchor.is_absolute() or not anchor.is_file():
        raise RuntimeError("external audit anchor must be an existing absolute file")
    backup_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(backup_dir, 0o700)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dump = backup_dir / f"agentjudge-{stamp}.dump"
    anchor_copy = Path(f"{dump}.anchor")
    manifest = Path(f"{dump}.manifest.json")
    checksum = Path(f"{dump}.bundle.sha256")
    temporary = Path(f"{dump}.partial")
    artifacts = (dump, anchor_copy, manifest, checksum)
    if any(path.exists() for path in (*artifacts, temporary)):
        raise RuntimeError("backup artifact already exists")

    lease = RuntimeLease()
    if not await lease.acquire():
        raise RuntimeError(
            "active AgentJudge runtime still owns supervision; stop it before backup"
        )
    try:
        audit = AuditStore()
        await audit.init()
        integrity = await audit.verify_integrity()
        if not integrity.get("ok"):
            raise RuntimeError(
                "source audit integrity is invalid: "
                + str(integrity.get("reason") or "unknown failure")
            )
        pool = await get_pool()
        async with pool.acquire() as connection:
            before = await capture_state(connection)
        anchor_before = _sha256(anchor)
        _pg_dump(dsn, temporary)
        if not temporary.is_file() or temporary.stat().st_size == 0:
            temporary.unlink(missing_ok=True)
            raise RuntimeError("pg_dump produced an empty artifact")
        async with pool.acquire() as connection:
            after = await capture_state(connection)
            drill_fixture = await capture_drill_fixture(connection)
        anchor_after = _sha256(anchor)
        if before != after or anchor_before != anchor_after:
            temporary.unlink(missing_ok=True)
            raise RuntimeError("database or external anchor changed during backup")

        os.replace(temporary, dump)
        _fsync_directory(dump.parent)
        shutil.copyfile(anchor, anchor_copy)
        _fsync_path(anchor_copy)
        _fsync_directory(anchor_copy.parent)
        if _sha256(anchor_copy) != anchor_after:
            raise RuntimeError("external anchor changed while it was copied")
        payload = {
            "schema": 1,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "database": {"file": dump.name, "sha256": _sha256(dump)},
            "external_anchor": {
                "file": anchor_copy.name, "sha256": _sha256(anchor_copy),
            },
            "state": after,
            "drill_fixture": drill_fixture,
        }
        _durable_text(
            manifest,
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        )
        _durable_text(
            checksum,
            "".join(
                f"{_sha256(path)}  {path.name}\n"
                for path in (dump, anchor_copy, manifest)
            ),
        )
        return dump
    except Exception:
        for path in (*artifacts, temporary):
            path.unlink(missing_ok=True)
        raise
    finally:
        await lease.release()
        await close_pool()


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: create_backup.py ABSOLUTE_BACKUP_DIRECTORY", file=sys.stderr)
        return 2
    backup_dir = Path(sys.argv[1])
    if not backup_dir.is_absolute():
        print("backup directory must be absolute", file=sys.stderr)
        return 2
    try:
        dump = asyncio.run(create_bundle(backup_dir))
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(dump)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
