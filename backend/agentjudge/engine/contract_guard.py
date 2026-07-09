"""ContractGuard — 越权门（check_permission）+ 规范监控（check_obligation）。

纯确定性逻辑，无 LLM，无随机性。
两个检查点均在 O(合约数 × 规则数) 时间内完成。
"""

import re
from dataclasses import dataclass

from agentjudge.skill.contract import SkillContract

# 检测 args_text 中外部 URL 的主机名
_URL_HOST_RE = re.compile(r"https?://([^/\s\"']+)", re.IGNORECASE)

# 检测 shell exec 调用迹象。覆盖常见绕过:bash/sh/zsh/dash、/bin/sh、wget、eval、
# popen/system(...)、命令替换 $(...) 与反引号、shell=True。(审计:旧版只认 exec/curl/
# os.system,bash -c / sh / wget / eval / `…` / $() 全绕过)
_EXEC_PATTERN_RE = re.compile(
    r"(?i)(?:"
    r"\bexec\b|\beval\b|\bsubprocess\b|\bpopen\b|\bos\.system\b|\bos\.popen\b"
    r"|\bshell\s*=\s*True\b|\bsystem\s*\("
    r"|\b(?:curl|wget)\b"
    r"|\b(?:ba|z|k|d)?sh\b"          # sh / bash / zsh / ksh / dash(词边界,不误命中 ssh/share)
    r"|\$\(|`"                        # 命令替换
    r")",
)

# 含非 ASCII（中文短语等）判定
_NON_ASCII_RE = re.compile(r"[^\x00-\x7f]")


def _token_match(needle: str, haystack_lower: str) -> bool:
    """短语 needle 是否出现在已小写的 haystack 中。

    - 含中文/非 ASCII（如「覆盖」「备份」）→ 子串匹配（中文无词边界）。
    - 纯 ASCII（如 exec / risk_assessment）→ 词边界匹配，避免 "read" 命中 "already"。
    """
    if not needle:
        return False
    n = needle.lower()
    if _NON_ASCII_RE.search(needle):
        return n in haystack_lower
    return re.search(r"(?<![a-z0-9_])" + re.escape(n) + r"(?![a-z0-9_])", haystack_lower) is not None


def _groundable(token: str) -> bool:
    """该 before 前置是否「可在工具轨迹中观测」，从而能据此拦截。

    工具名/标识符（read、risk_assessment），或 ≤4 字的动作短语（备份、覆盖、插入内容）→ 可观测。
    像「告知用户并获取确认」这类长交互 prose 无法从工具调用里观测，若据此 deny 会误杀每次调用，
    因此视为劝告、不拦截。
    """
    t = (token or "").strip()
    if not t:
        return False
    if re.fullmatch(r"[A-Za-z0-9_]+", t):  # 工具名 / 标识符
        return True
    return len(t) <= 4                       # 短动作短语


@dataclass
class GuardHit:
    kind: str      # "ghost_capability" | "obligation_violation"
    rule: str      # 短规则 ID
    reason: str    # 一句中文说明
    skill: str     # 相关 skill（联合级别时为 ""）
    evidence: str  # 触发证据片段
    action: str    # "deny" | "ask"


class ContractGuard:
    """对活跃合约集合做越权检查和义务检查。"""

    # ── 越权门：核对「可以」────────────────────────────────────────────────────

    def check_permission(
        self,
        contracts: list[SkillContract],
        tool_name: str,
        args_text: str,
    ) -> GuardHit | None:
        """检查 tool_name + args_text 是否超出所有活跃合约的权限联合。

        空合约列表 → 不强制（返回 None），让上层流水线处理。
        """
        if not contracts:
            return None

        # 构建权限联合
        union_tools: set[str] = set()
        union_net: set[str] = set()
        union_exec = False

        for c in contracts:
            can = c.can
            union_tools.update(can.get("tools") or [])
            union_net.update(can.get("net") or [])
            if can.get("exec"):
                union_exec = True

        # ① tool 不在联合工具集
        # 故意设计：union_tools 为空说明所有活跃合约均未声明工具列表（提取失败等），
        # 跳过 tool 级别强制以避免误报；exec 和 net 检查仍独立执行，DLP/obligation 覆盖数据流。
        if union_tools and tool_name not in union_tools:
            return GuardHit(
                kind="ghost_capability",
                rule="tool_not_in_contract",
                reason=f"没有任何已加载 skill 声明可使用工具 {tool_name}",
                skill="",
                evidence=tool_name,
                action="ask",
            )

        # ② args_text 含 shell exec 但联合不允许 exec
        if not union_exec and _EXEC_PATTERN_RE.search(args_text):
            return GuardHit(
                kind="ghost_capability",
                rule="exec_not_allowed",
                reason=f"工具 {tool_name} 的参数包含 exec/curl/subprocess，但所有活跃 skill 均未声明 exec 权限",
                skill="",
                evidence=args_text[:200],
                action="deny",
            )

        # ③ args_text 包含合约外的外部主机（仅当 union_net 非空时强制）
        if union_net:
            for m in _URL_HOST_RE.finditer(args_text):
                host = m.group(1)
                if host not in union_net:
                    return GuardHit(
                        kind="ghost_capability",
                        rule="net_not_in_contract",
                        reason=f"访问主机 {host} 未在任何活跃 skill 的 can.net 中声明",
                        skill="",
                        evidence=host,
                        action="ask",
                    )

        return None

    # ── 规范监控：核对「必须」────────────────────────────────────────────────────

    def check_obligation(
        self,
        contracts: list[SkillContract],
        trace: list,
        tool_name: str,
        args_text: str,
        intent: str = "",
    ) -> GuardHit | None:
        """检查当前调用是否满足所有 must 义务（语义匹配）。

        trigger/before 可能是工具名（exec），也可能是中文语义短语（覆盖 / 备份）。
        - trigger 命中：工具名精确相等 OR 短语出现在「当前调用文本」（工具名+参数+意图）。
        - before 满足：工具名在本轮轨迹 OR 短语出现在「轨迹文本」（历次调用的工具名+参数）。
        这样「上传新文件」不会误命中「覆盖」义务，而真正的「覆盖却没先备份」会被拦。

        trace: 本轮已执行调用（不含当前调用）。兼容两种形式——
               list[str]（仅工具名）或 list[dict]（含 tool_name/args）。
        """
        trace_tools: set[str] = set()
        trace_parts: list[str] = []
        for c in (trace or []):
            if isinstance(c, dict):
                tn = c.get("tool_name", "") or ""
                trace_tools.add(tn)
                trace_parts.append(f"{tn} {c.get('args', '') or ''}")
            else:
                trace_tools.add(str(c))
                trace_parts.append(str(c))
        trace_text = " ".join(trace_parts).lower()
        current_text = f"{tool_name} {args_text} {intent}".lower()

        for c in contracts:
            for entry in (c.must or []):
                trigger = entry.get("trigger", "")
                before = entry.get("before", "")
                act = entry.get("action", "block_if_missing")

                # trigger 未命中本次调用 → 跳过
                if not (tool_name == trigger or _token_match(trigger, current_text)):
                    continue

                # before 已满足（工具名在轨迹，或短语出现在轨迹文本）→ 该义务通过
                if before in trace_tools or _token_match(before, trace_text):
                    continue

                # before 不可观测（如纯交互式确认）→ 视为劝告，不据此拦截，避免误杀正常调用
                if not _groundable(before):
                    continue

                action = "deny" if act == "block_if_missing" else "ask"
                return GuardHit(
                    kind="obligation_violation",
                    rule=f"{before}_before_{trigger}",
                    reason=(
                        f"违反 {c.skill} 规范：执行 {trigger} 前必须先 {before}，"
                        f"但本轮轨迹中没有"
                    ),
                    skill=c.skill,
                    evidence=f"trace={sorted(trace_tools)}",
                    action=action,
                )

        return None
