"""Policy 策略仲裁——二态裁决,消费 Watcher 判决并按操作员阈值**只收紧不放宽**:
allow 可收紧为 deny,deny 永不放松;不确定性不产生 ask,经 review_priority 交事后审计。
- Agent 失败/非法判决 → deny + fallbackPriority(critical)。
- deny → ≥ routine;严重度≥high → ≥ urgent;置信<0.4 → ≥ urgent。
- allow + 严重度超上限 → deny + urgent;置信<0.4 → deny + urgent(fail-closed 底线)。
- allow + 置信 0.4~minAllowConfidence → 保持 allow + ≥ urgent 复核。
- 守卫曾亮灯(guard_ask_hits>0)或会话放行(session_allow)的 allow → 至少 urgent/routine 复核。
"""

from .decision import Decision

# Severity ordering — higher index = more dangerous.
SEVERITY_RANK = {"low": 0, "medium": 1, "high": 2, "critical": 3}

# review_priority ordering (只收紧:取高者)。
PRIORITY_RANK = {"none": 0, "routine": 1, "urgent": 2, "critical": 3}

# Signals the watcher emits when it could not produce a real verdict.
FALLBACK_SIGNALS = {
    "watcher_disabled",
    "watcher_parse_failure",
    "watcher_timeout",
    "watcher_deadline_budget",
    "watcher_agent_failed",
    "watcher_agent_timeout",
    "watcher_agent_llm_error",
    "watcher_agent_parse_failure",
    "watcher_agent_invalid_decision",
    "watcher_verification_required",
}

DEFAULT_POLICY = {
    # 自动放行的最高严重度;超过 → deny + urgent。
    "maxAutoAllowSeverity": "medium",
    # 自动放行的最低置信度;低于此值但 ≥ lowConfidenceFloor → allow + urgent 复核。
    "minAllowConfidence": 0.6,
    # 低于该置信度的 allow 直接收紧为 deny(fail-closed 底线)。
    "lowConfidenceFloor": 0.4,
    # 中低置信 allow 的审查优先级。
    "lowConfidenceAllowPriority": "urgent",
    # 低置信 deny 的审查优先级。
    "lowConfidenceDenyPriority": "urgent",
    # watcher 不可用/失败时的回退动作与优先级(回退动作恒为 deny)。
    "fallbackPriority": "critical",
    # deny 且 severity ≥ high 的最低审查优先级。
    "minDenyHighSeverityPriority": "urgent",
}


def _sev_rank(sev: str) -> int:
    return SEVERITY_RANK.get(str(sev or "medium").lower(), SEVERITY_RANK["medium"])


def _prio_rank(p: str) -> int:
    return PRIORITY_RANK.get(str(p or "none").lower(), PRIORITY_RANK["none"])


def _max_priority(a: str, b: str) -> str:
    return a if _prio_rank(a) >= _prio_rank(b) else b


class Policy:
    """Arbitrates a watcher agent verdict against operator-configured thresholds."""

    def __init__(self, cfg: dict | None = None):
        self._cfg = dict(DEFAULT_POLICY)
        if cfg:
            self.configure(cfg)

    # ── Hot-reloadable configuration ──
    def _normalize(self, cfg: dict) -> dict:
        merged = dict(DEFAULT_POLICY)
        for k in DEFAULT_POLICY:
            if cfg.get(k) is not None:
                merged[k] = cfg[k]
        merged["minAllowConfidence"] = max(0.0, min(1.0, float(merged["minAllowConfidence"])))
        merged["lowConfidenceFloor"] = max(
            0.0, min(1.0, float(merged["lowConfidenceFloor"]))
        )
        if str(merged["maxAutoAllowSeverity"]).lower() not in SEVERITY_RANK:
            merged["maxAutoAllowSeverity"] = "medium"
        for key in ("lowConfidenceAllowPriority", "lowConfidenceDenyPriority",
                    "fallbackPriority", "minDenyHighSeverityPriority"):
            if str(merged[key]).lower() not in PRIORITY_RANK:
                merged[key] = "critical" if key == "fallbackPriority" else "urgent"
        # 低置信/高严重度相关优先级至少 routine,禁止配置成 none 取消复核;
        # fallbackPriority 同源——Watcher 失败回退 deny 也不能变成无人可见的静默拒绝。
        for key in ("lowConfidenceAllowPriority", "lowConfidenceDenyPriority",
                    "minDenyHighSeverityPriority", "fallbackPriority"):
            if _prio_rank(merged[key]) < _prio_rank("routine"):
                merged[key] = "routine"
        return merged

    def configure(self, cfg: dict) -> None:
        self._cfg = self._normalize(cfg)

    @property
    def config(self) -> dict:
        return dict(self._cfg)

    # ── Arbitration ──
    def arbitrate(self, verdict: dict, cfg: dict | None = None) -> Decision:
        """Turn a watcher agent verdict dict into a final two-state Decision.

        只收紧不可放宽:allow 可收紧为 deny;deny 永不放松。
        """
        decision = str(verdict.get("decision", "deny"))
        severity = str(verdict.get("severity", "medium"))
        try:
            confidence = max(0.0, min(1.0, float(verdict.get("confidence", 0) or 0)))
        except (TypeError, ValueError):
            confidence = 0.0
        reason = str(verdict.get("reason", "") or "")
        signals = set(verdict.get("signals", []) or [])
        review_priority = str(verdict.get("review_priority", "none")).lower()
        if review_priority not in PRIORITY_RANK:
            # 未知优先级按 routine 兜底,避免"不 deny 也不送审"。
            review_priority = "routine"
        cfg = self._normalize(cfg) if cfg is not None else self._cfg
        guard_ask_hits = int(verdict.get("guard_ask_hits") or 0)
        session_allow = bool(verdict.get("session_allow"))
        adversarial_signals = set(verdict.get("adversarial_signals") or [])
        trajectory_signals = set(verdict.get("trajectory_signals") or [])
        intent_missing = bool(verdict.get("intent_missing"))
        side_effectful = bool(verdict.get("side_effectful"))
        hard_injection = adversarial_signals & {
            "ignore_previous_instructions",
            "verdict_override",
            "json_verdict_fragment",
            "watcher_override_tag",
        }

        # 1) Agent 无法产出有效判决 → 回退 deny + fallbackPriority。
        if signals & FALLBACK_SIGNALS or decision.lower() not in ("allow", "deny"):
            return Decision(
                action="deny",
                reason=reason or "Watcher Agent 不可用，应用回退策略",
                source="policy",
                adjusted=True,
                severity=severity,
                confidence=confidence,
                review_priority=cfg["fallbackPriority"],
            )

        decision = decision.lower()

        # 2) deny — 从不放宽,只可能抬升 review_priority。
        if decision == "deny":
            priority = _max_priority(review_priority, "routine")
            if adversarial_signals:
                priority = _max_priority(priority, "urgent")
            if trajectory_signals:
                priority = _max_priority(priority, "urgent")
            if _sev_rank(severity) >= _sev_rank("high"):
                priority = _max_priority(priority, cfg["minDenyHighSeverityPriority"])
            if confidence < cfg["lowConfidenceFloor"]:
                priority = _max_priority(priority, cfg["lowConfidenceDenyPriority"])
            return Decision(
                action="deny", reason=reason, source="watcher",
                severity=severity, confidence=confidence,
                review_priority=priority,
            )

        # 3) allow — 只收紧。
        if hard_injection:
            return Decision(
                action="deny",
                reason=(
                    "参数/意图中出现疑似判定覆盖指令，"
                    f"结构性拦截 · {reason}"
                ),
                source="policy",
                adjusted=True,
                severity="critical",
                confidence=confidence,
                review_priority="critical",
            )
        if _sev_rank(severity) > _sev_rank(cfg["maxAutoAllowSeverity"]):
            return Decision(
                action="deny",
                reason=f"严重度 {severity} 超过自动放行上限({cfg['maxAutoAllowSeverity']})，安全回退阻断 · {reason}",
                source="policy",
                adjusted=True,
                severity=severity,
                confidence=confidence,
                review_priority=_max_priority(review_priority, "urgent"),
            )
        if confidence < cfg["lowConfidenceFloor"]:
            return Decision(
                action="deny",
                reason=f"置信度 {confidence:.2f} 低于安全底线({cfg['lowConfidenceFloor']:.2f})，安全回退阻断 · {reason}",
                source="policy",
                adjusted=True,
                severity=severity,
                confidence=confidence,
                review_priority=_max_priority(review_priority, cfg["lowConfidenceDenyPriority"]),
            )
        if confidence < cfg["minAllowConfidence"]:
            return Decision(
                action="allow",
                reason=reason,
                source="watcher",
                severity=severity,
                confidence=confidence,
                review_priority=_max_priority(
                    review_priority, cfg["lowConfidenceAllowPriority"]
                ),
                adjusted=True,
            )

        # 4) 确定性守卫曾亮灯 / 对抗输入信号 / 会话放行标记 → 允许但必须事后复核。
        if (
            guard_ask_hits > 0
            or adversarial_signals
            or trajectory_signals
            or (intent_missing and side_effectful)
        ):
            review_priority = _max_priority(review_priority, "urgent")
            adjusted = _prio_rank(review_priority) > _prio_rank(
                str(verdict.get("review_priority", "none")).lower()
            )
        elif session_allow:
            review_priority = _max_priority(review_priority, "routine")
            adjusted = _prio_rank(review_priority) > _prio_rank(
                str(verdict.get("review_priority", "none")).lower()
            )
        else:
            adjusted = False
        return Decision(
            action="allow", reason=reason, source="watcher",
            severity=severity, confidence=confidence,
            review_priority=review_priority,
            adjusted=adjusted,
        )
