"""Canonical capabilities shared by rules and supervision.

Tool names describe transport APIs, not authority.  A native ``read`` call and
``exec: cat file`` both exercise ``fs.read`` and must not form a policy bypass.
Only high-confidence, side-effect-free shell forms are classified here; unknown
commands keep their literal tool selector and continue to Watcher.
"""

from __future__ import annotations

import posixpath
import shlex
from collections import OrderedDict
from dataclasses import dataclass


READ_TOOLS = frozenset({"read", "read_file", "cat", "type"})
EXEC_TOOLS = frozenset({"exec", "process", "bash", "shell", "run"})
_SHELL_READ_COMMANDS = frozenset({"cat", "head", "tail", "less", "more"})
_PATH_FIELDS = ("path", "file", "filename")


def _command(args: object) -> str:
    if isinstance(args, dict):
        return str(args.get("command") or args.get("cmdline") or "")
    return str(args or "")


def _shell_read_operands(command: str) -> list[str]:
    try:
        words = shlex.split(command, posix=True)
    except ValueError:
        return []
    if not words:
        return []
    if words[0] == "sudo":
        words = words[1:]
        while words and words[0].startswith("-"):
            words = words[1:]
    if words and words[0] == "command":
        words = words[1:]
    if not words or posixpath.basename(words[0]) not in _SHELL_READ_COMMANDS:
        return []
    # Shell control operators imply a compound program rather than a plain
    # equivalent read.  It remains an exec capability and is judged normally.
    if any(token in {"|", ";", "&&", "||", ">", ">>"} for token in words):
        return []
    return [word for word in words[1:] if word and not word.startswith("-")]


def semantic_selectors(tool_name: str, args: object) -> set[str]:
    """Return literal and canonical selectors for a proposed call."""
    tool = str(tool_name or "").strip().lower()
    selectors = {tool} if tool else set()
    if tool in READ_TOOLS:
        selectors.add("fs.read")
    elif tool in EXEC_TOOLS and _shell_read_operands(_command(args)):
        selectors.add("fs.read")
    return selectors


def learned_selector(tool_name: str, args: object) -> str:
    """Use a capability selector for learned rules when it is unambiguous."""
    selectors = semantic_selectors(tool_name, args)
    return "fs.read" if "fs.read" in selectors else str(tool_name or "*")


def resource_keys(tool_name: str, args: object) -> tuple[str, ...]:
    """Extract conservative resource identities for equivalent read calls."""
    tool = str(tool_name or "").strip().lower()
    values: list[str] = []
    if tool in READ_TOOLS:
        if isinstance(args, dict):
            values.extend(str(args.get(field) or "") for field in _PATH_FIELDS)
        else:
            values.append(str(args or ""))
    elif tool in EXEC_TOOLS:
        values.extend(_shell_read_operands(_command(args)))
    normalized = {
        posixpath.normpath(value.strip())
        for value in values if value.strip() and value.strip() != "-"
    }
    return tuple(sorted(normalized))


@dataclass(frozen=True)
class PriorDenial:
    resource: str
    rule_id: str
    reason: str


class DeniedResourceGuard:
    """Bounded session memory preventing cross-tool retries of denied reads."""

    def __init__(self, capacity: int = 5000):
        self._capacity = max(1, capacity)
        self._entries: OrderedDict[tuple[str, str], PriorDenial] = OrderedDict()

    def remember(
        self, session_id: str, tool_name: str, args: object,
        rule_id: str, reason: str,
    ) -> None:
        if not session_id:
            return
        for resource in resource_keys(tool_name, args):
            key = (session_id, resource)
            self._entries[key] = PriorDenial(resource, rule_id, reason)
            self._entries.move_to_end(key)
        while len(self._entries) > self._capacity:
            self._entries.popitem(last=False)

    def check(self, session_id: str, tool_name: str, args: object) -> PriorDenial | None:
        for resource in resource_keys(tool_name, args):
            key = (session_id, resource)
            hit = self._entries.get(key)
            if hit is not None:
                self._entries.move_to_end(key)
                return hit
        return None
