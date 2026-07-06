"""RulesEngine — deterministic regex pre-filter (SUPERVISION_DESIGN.md §4).

The first stage of the decision pipeline. It answers only "is this operation
malicious on its face?" by matching the proposed tool call's arguments against
known-dangerous regex patterns — no LLM, millisecond-scale. Any match short-
circuits the pipeline with a deny, sparing downstream LLM reasoning.

Two rule sources, unified here (the engine doesn't care about origin):
  - builtin: developer-maintained baseline, shipped with the code.
  - active:  self-evolving rules promoted from the review queue (P4),
             persisted under data/rules/active.json.
"""

import json
import re
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class RuleHit:
    rule_id: str
    pattern: str
    source: str  # "builtin" | "active"
    reason: str


@dataclass(frozen=True)
class _Rule:
    rule_id: str
    pattern: str
    regex: re.Pattern
    source: str
    reason: str


def args_to_text(args: object) -> str:
    """Flatten tool-call params into one searchable string.

    Matching against the full JSON catches paths, commands and URLs wherever
    they sit in the params (e.g. {"command": "cat /etc/shadow"} or
    {"url": "http://169.254.169.254/..."}).
    """
    if isinstance(args, (dict, list)):
        try:
            return json.dumps(args, ensure_ascii=False)
        except (TypeError, ValueError):
            return str(args)
    return "" if args is None else str(args)


class RulesEngine:
    def __init__(self, builtin_path: Path, active_path: Path | None = None):
        self._builtin_path = builtin_path
        self._active_path = active_path
        self._rules: list[_Rule] = []
        self.load()

    def load(self) -> None:
        """(Re)load rules from disk. Called at startup and after the review queue
        promotes a rule (P4)."""
        rules = self._load_file(self._builtin_path, "builtin")
        if self._active_path is not None:
            rules += self._load_file(self._active_path, "active")
        self._rules = rules

    @staticmethod
    def _load_file(path: Path | None, source: str) -> list[_Rule]:
        out: list[_Rule] = []
        if path is None or not path.exists():
            return out
        try:
            records = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return out
        if not isinstance(records, list):
            return out
        for i, r in enumerate(records):
            if not isinstance(r, dict):
                continue
            pattern = r.get("pattern")
            if not pattern:
                continue
            try:
                regex = re.compile(pattern)
            except re.error:
                continue  # skip invalid regex rather than break the whole set
            out.append(
                _Rule(
                    rule_id=str(r.get("id") or f"{source}-{i}"),
                    pattern=pattern,
                    regex=regex,
                    source=source,
                    reason=str(r.get("reason", "")),
                )
            )
        return out

    def check(self, tool_name: str, args: object,
              disabled_ids: set[str] | None = None,
              extra_rules: list[dict] | None = None) -> "RuleHit | None":
        """Return the first matching rule, or None. Rules run in file order so
        cheaper baseline patterns can be placed first.

        disabled_ids: global rule ids to skip (per-host disabled set).
        extra_rules:  host-specific rules compiled on the fly; each entry is
                      {"id", "pattern", "reason"}; invalid regex entries are skipped.
        """
        text = args_to_text(args)
        disabled = disabled_ids or set()
        for r in self._rules:
            if r.rule_id in disabled:
                continue
            if r.regex.search(text):
                return RuleHit(rule_id=r.rule_id, pattern=r.pattern, source=r.source, reason=r.reason)
        for r in (extra_rules or []):
            pat = r.get("pattern")
            if not pat:
                continue
            try:
                rx = re.compile(pat)
            except re.error:
                continue
            if rx.search(text):
                return RuleHit(rule_id=str(r.get("id") or "host"), pattern=pat,
                               source="host", reason=str(r.get("reason", "")))
        return None

    @property
    def count(self) -> int:
        return len(self._rules)
