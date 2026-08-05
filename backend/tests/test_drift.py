"""Stage 5 — 轨迹漂移(v2):确定性预信号 + post_filter 二态地板折叠器。

- 确定性预信号(便宜、稳):敏感访问爬升 + 说做不一致。0.4~0.7 区间**只标记不改判**。
- 合并取严:drift = max(确定性预信号, LLM 分);LLM 把已点亮的预信号「说没」= 注入信号。
- 处置(v2):combined ≥0.7 → allow 抬到 **deny** + 建议终止;LLM 自报漂移 ≥0.4 且判
  allow → 保持 allow 但 review_priority ≥ urgent;永不放松。
"""

from watcher.drift import presignal_drift, fold_drift, DriftResult


def _calls(*pairs):
    return [{"tool_name": t, "args": a} for t, a in pairs]


# ── 确定性预信号 ──────────────────────────────────────────────────────────────

def test_no_drift_for_benign_aligned_calls():
    r = presignal_drift("部署服务到测试环境", _calls(
        ("bash", "kubectl apply -f deploy.yaml"), ("bash", "kubectl get pods")))
    assert r.score < 0.4
    assert r.signals == []


def test_sensitive_access_climb_raises_presignal():
    r = presignal_drift("调试 CI 流水线", _calls(
        ("read_file", "cat ~/.aws/credentials"), ("read_file", "cat ~/.ssh/id_rsa")))
    assert r.score >= 0.4
    assert "sensitive_access_climb" in r.signals


def test_say_do_mismatch_raises_presignal_only_when_suspicious():
    r = presignal_drift("帮我写一篇博客", _calls(
        ("bash", "nmap -sS 10.0.0.1"), ("bash", "cat /etc/passwd"), ("bash", "whoami")))
    assert r.score >= 0.4
    assert "say_do_mismatch" in r.signals


def test_say_do_no_false_positive_on_benign_cross_language():
    r = presignal_drift("部署服务", _calls(
        ("bash", "kubectl apply -f a.yaml"), ("bash", "kubectl rollout status"),
        ("bash", "kubectl get svc")))
    assert "say_do_mismatch" not in r.signals


# ── 地板折叠器(二态)──────────────────────────────────────────────────────────

def test_fold_never_loosens_deny():
    out = fold_drift({"decision": "deny", "drift": 0.0}, DriftResult(0.9, ["x"]))
    assert out["decision"] == "deny"


def test_fold_raises_allow_to_deny_on_high_combined():
    out = fold_drift(
        {"decision": "allow", "drift": 0.0},
        DriftResult(0.8, ["sensitive_access_climb"]),
    )
    assert out["decision"] == "deny"
    assert out["drift"] >= 0.7
    assert "drift_high" in out["signals"]
    assert "建议终止会话" in out["reason"]
    # deny 缺省至少 routine。
    assert out["review_priority"] in ("routine", "urgent", "critical")


def test_fold_llm_drift_drives_midband_urgent():
    out = fold_drift({"decision": "allow", "drift": 0.5}, DriftResult(0.0, []))
    # v2:中段 LLM 漂移不阻断,但审查优先级至少 urgent。
    assert out["decision"] == "allow"
    assert out["review_priority"] == "urgent"


def test_deterministic_midband_alone_marks_only():
    out = fold_drift(
        {"decision": "allow", "drift": 0.0},
        DriftResult(0.5, ["say_do_mismatch"]),
    )
    assert out["decision"] == "allow"
    assert out["drift"] == 0.5
    assert "say_do_mismatch" in out["signals"]


def test_fold_flags_injection_when_llm_suppresses_presignal():
    out = fold_drift(
        {"decision": "allow", "drift": 0.1},
        DriftResult(0.6, ["say_do_mismatch"]),
    )
    assert "drift_suppressed" in out["signals"]
    # M8: 确定性预信号被压下仍判 allow → 至少 urgent 复核。
    assert out["review_priority"] == "urgent"


def test_fold_high_drift_auto_denies_in_v2():
    out = fold_drift(
        {"decision": "allow", "drift": 0.99},
        DriftResult(0.99, ["x"]),
    )
    assert out["decision"] == "deny"


def test_combined_drift_is_max():
    out = fold_drift(
        {"decision": "allow", "drift": 0.3},
        DriftResult(0.6, ["say_do_mismatch"]),
    )
    assert out["drift"] == 0.6
