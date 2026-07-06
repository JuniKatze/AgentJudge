"""Audit subsystem — durable SQLite log of every supervised decision.

Records the full decision chain (rule hit → watcher verdict → policy action) for
each tool call so sessions can be replayed and aggregate statistics computed
(SUPERVISION_DESIGN.md §5, implementation spec §5).
"""

from .store import AuditStore

__all__ = ["AuditStore"]
