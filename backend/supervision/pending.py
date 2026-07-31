"""Pending approvals with first-writer-wins semantics."""

from typing import Any


class PendingApprovals:
    """Small registry that keeps pending-state ownership out of the pipeline."""

    def __init__(self):
        self._items: dict[str, dict[str, Any]] = {}
        self._resolved_by: dict[str, str] = {}

    def add(self, tool_call_id: str, item: dict[str, Any]) -> None:
        self._items[tool_call_id] = item
        self._resolved_by.pop(tool_call_id, None)

    def pop(self, tool_call_id: str) -> dict[str, Any] | None:
        return self._items.pop(tool_call_id, None)

    def claim(self, tool_call_id: str, operator: str) -> tuple[dict[str, Any] | None, str]:
        """Atomically claim a pending item in the single event-loop thread."""
        item = self._items.pop(tool_call_id, None)
        if item is None:
            return None, self._resolved_by.get(tool_call_id, "")
        self._resolved_by[tool_call_id] = operator
        if len(self._resolved_by) > 4000:
            oldest = next(iter(self._resolved_by))
            self._resolved_by.pop(oldest, None)
        return item, operator

    def get(self, tool_call_id: str) -> dict[str, Any] | None:
        return self._items.get(tool_call_id)

    def items(self):
        return self._items.items()

    def clear(self) -> None:
        self._items.clear()

    def __bool__(self) -> bool:
        return bool(self._items)
