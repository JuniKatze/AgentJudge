"""Validation helpers for the deterministic-rule learning lifecycle."""

import re

from .safe_regex import RegexError, RegexMatchTimeout, compile_pattern, search_with_timeout

MAX_PATTERN_LENGTH = 1000

# A conservative guard against common catastrophic nested-quantifier shapes.
_NESTED_QUANTIFIER = re.compile(r"\([^)]*[+*][^)]*\)[+*{]")
_AMBIGUOUS_QUANTIFIED_GROUP = re.compile(
    r"\((?:\?:)?[^)]*(?:\||[+*?{])[^)]*\)(?:[+*]|\{\d*,?\d*\})"
)
_BACKREFERENCE = re.compile(r"\\(?:[1-9][0-9]*|g<[^>]+>)")
_REPEATED_WILDCARD = re.compile(r"(?:\.\*|\.\+).*(?:\.\*|\.\+)")

BENIGN_COMMANDS = (
    "rm -rf ./build/cache",
    "rm -rf node_modules",
    "rm -rf .cache",
    "ls -la",
    "echo hello",
    "git status",
    "pytest -q",
    "pip install",
    "npm install",
    "make clean",
)


def validate_pattern(pattern: str) -> tuple[bool, str]:
    if not isinstance(pattern, str) or not pattern.strip():
        return False, "empty pattern"
    if len(pattern) > MAX_PATTERN_LENGTH:
        return False, "pattern too long"
    if _NESTED_QUANTIFIER.search(pattern):
        return False, "nested quantifier is not allowed"
    if _AMBIGUOUS_QUANTIFIED_GROUP.search(pattern):
        return False, "ambiguous quantified group is not allowed"
    if _BACKREFERENCE.search(pattern):
        return False, "backreferences are not allowed"
    if _REPEATED_WILDCARD.search(pattern):
        return False, "repeated wildcard quantifiers are not allowed"
    try:
        compile_pattern(pattern)
    except RegexError as exc:
        return False, f"invalid regex: {exc}"
    return True, ""


def admission_conflicts(pattern: str) -> list[str]:
    valid, _ = validate_pattern(pattern)
    if not valid:
        return list(BENIGN_COMMANDS)
    regex = compile_pattern(pattern)
    conflicts = []
    for command in BENIGN_COMMANDS:
        try:
            if search_with_timeout(regex, command):
                conflicts.append(command)
        except RegexMatchTimeout:
            # A rule that cannot be evaluated predictably is unsafe to promote.
            return list(BENIGN_COMMANDS)
    return conflicts


# ── Candidate merging (normalised skeleton key) ─────────────────────────────

_SKELETON_PATH = re.compile(r"(?<![\w\\])/(?:[\w.\-~]+/)*[\w.\-~]+")
_SKELETON_NUMBER = re.compile(r"\b\d+\b")
_SKELETON_WS = re.compile(r"\s+")


def normalize_pattern_skeleton(pattern: str) -> str:
    """String-level skeleton used to merge similar candidates.

    Concrete absolute paths and numbers collapse to placeholders so variants
    of the same rule shape (``rm -rf /home/a/build`` vs ``rm -rf /srv/b``)
    share one key. Deliberately naive: no regex semantics, no ML.
    """
    text = str(pattern or "")
    text = _SKELETON_PATH.sub("/<PATH>", text)
    text = _SKELETON_NUMBER.sub("<NUM>", text)
    return _SKELETON_WS.sub(" ", text).strip()


def same_candidate_key(tool_a: str, pattern_a: str, tool_b: str, pattern_b: str) -> bool:
    """True when two candidates share the merge key (tool selector + skeleton)."""
    if (tool_a or "*") != (tool_b or "*"):
        return False
    if pattern_a == pattern_b:
        return True
    return normalize_pattern_skeleton(pattern_a) == normalize_pattern_skeleton(pattern_b)


# ── Containment / semantic conflict warnings ────────────────────────────────

def _selectors_overlap(selector_a: str, selector_b: str) -> bool:
    a = selector_a or "*"
    b = selector_b or "*"
    return a == "*" or b == "*" or a == b


def _patterns_overlap(pattern_a: str, pattern_b: str) -> bool:
    """Cheap overlap proxy: string containment or equal normalised skeleton."""
    if pattern_a in pattern_b or pattern_b in pattern_a:
        return True
    return normalize_pattern_skeleton(pattern_a) == normalize_pattern_skeleton(pattern_b)


def pattern_conflict_warnings(
    pattern: str,
    tool_selector: str,
    action: str,
    others: list[dict],
) -> list[str]:
    """Warn (never block) about containment/action conflicts with peer rules.

    ``others`` are dicts with ``pattern``, ``tool_selector`` (or
    ``source_tool``), ``action`` and optionally ``id``/``status`` keys —
    candidates or active rules both fit.
    """
    warnings: list[str] = []
    new_pattern = str(pattern or "")
    new_action = action or "deny"
    if not new_pattern:
        return warnings
    for peer in others:
        peer_pattern = str(peer.get("pattern") or "")
        if not peer_pattern or peer_pattern == new_pattern:
            continue
        peer_selector = peer.get("tool_selector", peer.get("source_tool", "*"))
        if not _selectors_overlap(tool_selector, str(peer_selector or "*")):
            continue
        if not _patterns_overlap(new_pattern, peer_pattern):
            continue
        label = f"#{peer.get('id')}" if peer.get("id") is not None else "已有规则"
        warnings.append(
            f"与规则 {label} 的 pattern 互相包含（{peer_pattern[:60]}），命中范围重叠"
        )
        peer_action = str(peer.get("action") or "deny")
        if peer_action != new_action:
            warnings.append(
                f"与规则 {label} 命中范围重叠但动作冲突（{peer_action} vs {new_action}）"
            )
    return warnings


# ── Quantified promotion advice ─────────────────────────────────────────────

# Scoring (0-100, higher = safer to promote):
#   base      = candidate confidence × 100          (enqueue gate guarantees ≥ 80)
#   shadow    = +4 per shadow hit, capped at +16     (real traffic survived)
#   feedback  = −20 per operator false-positive mark (direct negative evidence)
#   corpus    = −10 per benign-corpus hit, capped −30 (static over-match signal)
#   replay    = −30 × historical-hit ratio           (potential blast radius)
# Verdict: score ≥ 75 and no false positives → "promote";
#          score < 50 or false positives > shadow hits → "reject";
#          otherwise → "observe". Advisory only — never auto-activates.

_PROMOTE_THRESHOLD = 75.0
_REJECT_THRESHOLD = 50.0


def promotion_advice(
    confidence: float,
    shadow_hits: int,
    false_positives: int,
    corpus_hits: int = 0,
    replay: dict | None = None,
) -> dict:
    """Pure, quantified promote/observe/reject suggestion for a shadow rule.

    ``replay`` is the optional output of ``engine.replay.replay_pattern``; only
    an ``ok`` status with a meaningful sample influences the score.
    """
    shadow_hits = max(0, int(shadow_hits or 0))
    false_positives = max(0, int(false_positives or 0))
    corpus_hits = max(0, int(corpus_hits or 0))

    score = round(float(confidence or 0) * 100, 1)
    reasons = [f"候选置信度 {float(confidence or 0):.2f}（基础分 {score:.0f}）"]

    hit_bonus = min(shadow_hits * 4, 16)
    if shadow_hits:
        score += hit_bonus
        reasons.append(f"影子命中 {shadow_hits} 次（+{hit_bonus}）")
    else:
        reasons.append("尚无影子命中，缺乏真实流量验证")

    if false_positives:
        penalty = false_positives * 20
        score -= penalty
        reasons.append(f"操作员标记误报 {false_positives} 次（−{penalty}）")

    if corpus_hits:
        penalty = min(corpus_hits * 10, 30)
        score -= penalty
        reasons.append(f"命中内置良性语料 {corpus_hits} 条（−{penalty}），存在过度匹配风险")

    if replay and replay.get("status") == "ok" and int(replay.get("sampled") or 0) >= 20:
        ratio = float(replay.get("ratio") or 0)
        if ratio > 0:
            penalty = round(ratio * 30, 1)
            score -= penalty
            reasons.append(
                f"历史回放命中 {replay.get('matched')}/{replay.get('sampled')}"
                f"（{ratio:.0%}，−{penalty:.0f}），潜在影响面较大"
            )
        else:
            reasons.append(f"历史回放 {replay.get('sampled')} 条样本无命中")

    score = max(0.0, min(100.0, round(score, 1)))
    if score >= _PROMOTE_THRESHOLD and false_positives == 0:
        recommendation = "promote"
    elif score < _REJECT_THRESHOLD or false_positives > shadow_hits:
        recommendation = "reject"
    else:
        recommendation = "observe"
    return {
        "recommendation": recommendation,
        "score": score,
        "reasons": reasons,
    }
