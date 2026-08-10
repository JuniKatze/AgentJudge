"""RulesEngine — deterministic rule evaluator.
First stage of the decision pipeline: match the proposed tool call's arguments
against known-dangerous regex patterns — no LLM, millisecond-scale — and any
match short-circuits with a deny. Two governed inputs are unified here: builtin
(code-shipped baseline) and scoped (active global/group rules from PostgreSQL).
"""

import json
from dataclasses import dataclass
from pathlib import Path

from .learning import validate_pattern
from .capabilities import semantic_selectors
from .safe_regex import (
    RegexError, RegexMatchTimeout, compile_pattern, search_with_timeout,
)


@dataclass(frozen=True)
class RuleHit:
    rule_id: str
    pattern: str
    source: str  # "builtin" | "global" | "group"
    reason: str
    action: str = "deny"
    severity: str = "high"
    mandatory: bool = False
    version: int = 1


@dataclass(frozen=True)
class _Rule:
    rule_id: str
    pattern: str
    regex: object
    source: str
    reason: str
    tool_selector: str = "*"
    action: str = "deny"
    severity: str = "high"
    mandatory: bool = False
    version: int = 1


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


def _tool_matches(selector: str, tool_name: str, args: object) -> bool:
    """Match literal tool names or canonical capabilities such as fs.read."""
    sel = str(selector or "").strip()
    if sel in ("", "*"):
        return True
    expected = {s.strip().lower() for s in sel.split(",") if s.strip()}
    return bool(expected & semantic_selectors(tool_name, args))


class RulesEngine:
    def __init__(self, builtin_path: Path):
        self._builtin_path = builtin_path
        self._rules: list[_Rule] = []
        self.load()

    def load(self) -> None:
        """Reload the code-shipped deterministic baseline."""
        self._rules = self._load_file(self._builtin_path, "builtin")

    @staticmethod
    def _load_file(path: Path | None, source: str) -> list[_Rule]:
        out: list[_Rule] = []
        if path is None or not path.exists():
            raise FileNotFoundError(f"{source} rules file not found: {path}")
        try:
            records = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"cannot load {source} rules from {path}: {exc}") from exc
        if not isinstance(records, list):
            raise ValueError(f"{source} rules must be a JSON array: {path}")
        for i, r in enumerate(records):
            if not isinstance(r, dict):
                continue
            pattern = r.get("pattern")
            if not pattern:
                continue
            try:
                regex = compile_pattern(pattern)
            except RegexError:
                continue  # skip invalid regex rather than break the whole set
            out.append(
                _Rule(
                    rule_id=str(r.get("id") or f"{source}-{i}"),
                    pattern=pattern,
                    regex=regex,
                    source=source,
                    reason=str(r.get("reason", "")),
                    tool_selector=str(r.get("tool_selector") or "*"),
                    action=str(r.get("action") or "deny"),
                    severity=str(r.get("severity") or "high"),
                    mandatory=bool(r.get("mandatory")),
                    version=int(r.get("version") or 1),
                )
            )
        return out

    def check(self, tool_name: str, args: object,
              disabled_ids: set[str] | None = None,
              extra_rules: list[dict] | None = None) -> "RuleHit | None":
        """Return the first matching rule, or None. Rules run in file order so
        cheaper baseline patterns can be placed first.

        disabled_ids: non-mandatory rule ids excluded by an approved exception;
        extra_rules: effective global/group rules compiled on the fly (invalid regex skipped).
        """
        text = args_to_text(args)
        disabled = disabled_ids or set()
        for r in self._rules:
            if r.rule_id in disabled and not r.mandatory:
                continue
            if not _tool_matches(r.tool_selector, tool_name, args):
                continue
            try:
                matched = search_with_timeout(r.regex, text)
            except RegexMatchTimeout:
                return RuleHit(
                    rule_id=r.rule_id, pattern=r.pattern, source=r.source,
                    reason=f"{r.reason}（规则匹配超时，fail-closed）",
                    action="deny", severity="high", mandatory=r.mandatory,
                    version=r.version,
                )
            if matched:
                return RuleHit(
                    rule_id=r.rule_id, pattern=r.pattern, source=r.source,
                    reason=r.reason, action=r.action, severity=r.severity,
                    mandatory=r.mandatory, version=r.version,
                )
        for r in (extra_rules or []):
            selector = str(r.get("tool_selector") or "*")
            if not _tool_matches(selector, tool_name, args):
                continue
            pat = r.get("pattern")
            if not pat:
                continue
            valid, _ = validate_pattern(str(pat))
            if not valid:
                continue
            try:
                rx = compile_pattern(pat)
            except RegexError:
                continue
            try:
                matched = search_with_timeout(rx, text)
            except RegexMatchTimeout:
                return RuleHit(
                    rule_id=str(r.get("id") or "scoped"), pattern=pat,
                    source=str(r.get("scope_type") or "group"),
                    reason="外部规则匹配超时，fail-closed",
                    action="deny", severity="high",
                    mandatory=bool(r.get("mandatory")),
                    version=int(r.get("version") or 1),
                )
            if matched:
                return RuleHit(
                    rule_id=str(r.get("id") or "scoped"), pattern=pat,
                    source=str(r.get("scope_type") or "group"),
                    reason=str(r.get("reason", "")),
                    action=str(r.get("action") or "deny"),
                    severity=str(r.get("severity") or "high"),
                    mandatory=bool(r.get("mandatory")),
                    version=int(r.get("version") or 1),
                )
        return None

    def check_shadow(
        self, tool_name: str, args: object, shadow_rules: list[dict] | None = None
    ) -> "RuleHit | None":
        """Evaluate shadow rules without changing the enforcement result."""
        text = args_to_text(args)
        for rule in shadow_rules or []:
            selector = str(rule.get("tool_selector") or "*")
            if not _tool_matches(selector, tool_name, args):
                continue
            pattern = rule.get("pattern")
            if not pattern:
                continue
            valid, _ = validate_pattern(str(pattern))
            if not valid:
                continue
            try:
                regex = compile_pattern(pattern)
            except RegexError:
                continue
            try:
                matched = search_with_timeout(regex, text)
            except RegexMatchTimeout:
                # Shadow rules are observational and cannot change enforcement.
                continue
            if matched:
                return RuleHit(
                    rule_id=str(rule.get("id") or "shadow"),
                    pattern=pattern,
                    source="shadow",
                    reason=str(rule.get("reason") or ""),
                    action=str(rule.get("action") or "deny"),
                    severity=str(rule.get("severity") or "high"),
                )
        return None

    @property
    def count(self) -> int:
        return len(self._rules)

    @property
    def builtin_rules(self) -> list[dict]:
        """Serializable baseline rules for governance and audit views."""
        return [
            {
                "id": rule.rule_id,
                "pattern": rule.pattern,
                "reason": rule.reason,
                "action": rule.action,
                "severity": rule.severity,
                "mandatory": rule.mandatory,
                "version": rule.version,
            }
            for rule in self._rules
            if rule.source == "builtin"
        ]
