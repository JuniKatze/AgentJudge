"""Independent append-only anchor for database audit-chain tips."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import stat
from pathlib import Path


def _canonical(payload: dict) -> bytes:
    return json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")


def prepare(path: Path) -> None:
    if not path.parent.is_dir():
        raise RuntimeError(f"external audit anchor parent does not exist: {path.parent}")
    if path.is_symlink():
        raise RuntimeError("external audit anchor must not be a symbolic link")
    flags = os.O_RDWR | os.O_APPEND | os.O_CREAT
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(path, flags, 0o600)
    except OSError as exc:
        raise RuntimeError(f"external audit anchor is not readable/writable: {exc}") from exc
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise RuntimeError("external audit anchor must be a regular file")
        os.fsync(fd)
    finally:
        os.close(fd)


def append(path: Path, key: bytes, payload: dict) -> None:
    mac = hmac.new(key, _canonical(payload), hashlib.sha256).hexdigest()
    data = _canonical({**payload, "mac": mac}) + b"\n"
    flags = os.O_WRONLY | os.O_APPEND
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(path, flags)
    try:
        os.write(fd, data)
        os.fsync(fd)
    finally:
        os.close(fd)


def read(path: Path | None, key: bytes) -> tuple[dict[str, dict], str | None]:
    if path is None:
        return {}, "external audit anchor is not configured"
    if not path.exists():
        return {}, "external audit anchor is unavailable"
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(path, flags)
        latest: dict[str, dict] = {}
        with os.fdopen(fd, "rb") as stream:
            for line_no, raw in enumerate(stream, 1):
                if not raw.endswith(b"\n"):
                    return {}, f"external anchor has an incomplete line at {line_no}"
                try:
                    item = json.loads(raw)
                except (UnicodeDecodeError, json.JSONDecodeError):
                    return {}, f"external anchor is invalid JSON at line {line_no}"
                if not isinstance(item, dict):
                    return {}, f"external anchor is not an object at line {line_no}"
                mac = str(item.pop("mac", ""))
                expected = hmac.new(key, _canonical(item), hashlib.sha256).hexdigest()
                if not mac or not hmac.compare_digest(mac, expected):
                    return {}, f"external anchor MAC mismatch at line {line_no}"
                if item.get("v") != 1 or item.get("type") not in {
                    "tip", "adopted_tip", "retention_tombstone",
                }:
                    return {}, f"external anchor event is unsupported at line {line_no}"
                session_id = item.get("session_id")
                if not isinstance(session_id, str) or not session_id:
                    return {}, f"external anchor has no session id at line {line_no}"
                latest[session_id] = item
        return latest, None
    except OSError as exc:
        return {}, f"external anchor cannot be read: {exc}"


def read_latest(path: Path | None, key: bytes) -> tuple[dict | None, str | None]:
    """Verify and return only the latest complete anchor event.

    Readiness uses this bounded tail read between low-frequency full scans.  It
    intentionally does not claim to replace :func:`read`, which remains the
    authority for startup and background verification of the entire file.
    """
    if path is None:
        return None, "external audit anchor is not configured"
    if not path.exists():
        return None, "external audit anchor is unavailable"
    if path.is_symlink():
        return None, "external audit anchor must not be a symbolic link"
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(path, flags)
        with os.fdopen(fd, "rb") as stream:
            size = os.fstat(stream.fileno()).st_size
            if size == 0:
                return None, None
            stream.seek(-1, os.SEEK_END)
            if stream.read(1) != b"\n":
                return None, "external anchor has an incomplete latest line"
            position = size - 1
            chunks: list[bytes] = []
            while position > 0:
                width = min(4096, position)
                position -= width
                stream.seek(position)
                chunk = stream.read(width)
                newline = chunk.rfind(b"\n")
                if newline >= 0:
                    chunks.append(chunk[newline + 1:])
                    break
                chunks.append(chunk)
            raw = b"".join(reversed(chunks))
        try:
            item = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None, "external anchor latest line is invalid JSON"
        if not isinstance(item, dict):
            return None, "external anchor latest line is not an object"
        mac = str(item.pop("mac", ""))
        expected = hmac.new(key, _canonical(item), hashlib.sha256).hexdigest()
        if not mac or not hmac.compare_digest(mac, expected):
            return None, "external anchor latest line MAC mismatch"
        if item.get("v") != 1 or item.get("type") not in {
            "tip", "adopted_tip", "retention_tombstone",
        }:
            return None, "external anchor latest event is unsupported"
        if not isinstance(item.get("session_id"), str) or not item["session_id"]:
            return None, "external anchor latest event has no session id"
        return item, None
    except OSError as exc:
        return None, f"external anchor cannot be read: {exc}"
