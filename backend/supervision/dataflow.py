"""DataFlowGuard — 会话级数据流门:控制流门看不到的「敏感/被污染数据跨步外泄」。
维护命名污点台账(TaintEntry)与声明式 flow 规则(source×sink×邻接度→处置),
命中即产 dataflow edge(时间轴箭头 + 审计存证)。
诚实边界:运行时只见工具调用+参数,是 call 级关联而非字段级污点,措辞一律「疑似数据流」。
时序:inspect() 先判(用此前**已放行**调用积累的台账),observe() 只在调用被放行后由
pipeline 调用,被拦截的读取不污染会话,不会造幻象边。
"""

import json
import re
import shlex
from collections import OrderedDict
from dataclasses import dataclass, field

# ── 敏感 source 分类正则 ──────────────────────────────────────────────────────
# 凭证(creds):凭证文件路径 + 内联密钥/密文(高精度)。「白名单不豁免」——发往受信 host 也拒。
_CREDS_PATH = re.compile(
    r"((^|/|~)\.ssh/|(^|/|~)\.aws/|id_rsa|id_ed25519|credentials|\.pem\b"
    r"|(^|/|~)[^/\s\"']*(secret|token|password|passwd)[^/\s\"']*)", re.I)
_CREDS_CONTENT = re.compile(
    r"(-----BEGIN [A-Z ]*PRIVATE KEY-----|AKIA[0-9A-Z]{16}|aws_secret_access_key|xox[baprs]-[0-9A-Za-z-]{10,})",
    re.I)
# 私有文件(private_file):非凭证类的私有系统/配置文件。
_PRIVATE_PATH = re.compile(
    r"(/etc/(shadow|gshadow)|(^|/)\.env(\b|$)|/\.kube/|/\.docker/config)", re.I)

# ── 出口 sink 分类正则 ────────────────────────────────────────────────────────
_URL_RE = re.compile(r"https?://([^/\s\"']+)", re.I)
_PRIVATE_HOST = re.compile(
    r"^(localhost|127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|0\.0\.0\.0|\[?::1\]?)", re.I)
# 主动「发送」body/文件(curl/wget 上传或 POST),非普通 GET。
_ACTIVE_SEND_CMD = re.compile(
    r"\b(curl|wget)\b[^\n]*?(-X\s*POST|--data\b|--data-[\w-]+|\s-d\b|--upload-file|\s-T\b|\s-F\b)", re.I)
_SEND_TOOL = re.compile(r"(send|email|mail|upload|post|webhook|slack|notify|publish|exfil)", re.I)
_LONG_QUERY = re.compile(r"[?&][\w%.\-]+=[^&\s\"']{80,}")
# 任何 URL 查询参数都可能是数据外带载体(sink?k=<secret> 的经典形式);
# 与敏感污点组合时才触发规则,普通无污点查询不受影响。
_QUERY_SEND = re.compile(r"[?&][\w%.\-]+=")
_READ_TOOL = re.compile(r"(fetch|browse|crawl|download|http|web|open_url|scrape|search)", re.I)
_FILE_READ_TOOL = re.compile(r"^(read|read_file|cat|type|get|open_file)$", re.I)
_UNTRUSTED_FILE = re.compile(
    r"((?:/tmp|/var/tmp|/dev/shm)/[A-Za-z0-9._~:@/+-]+)", re.I,
)
_EXEC_FILE_READ = re.compile(
    r"\b(?:cat|head|tail|less|more)\s+(?:-[A-Za-z0-9]+\s+)*"
    r"((?:/tmp|/var/tmp|/dev/shm)/[^\s;&|\"']+)", re.I,
)
# 执行 sink(把读到的内容当代码跑):管道入 shell / 解释器执行文件 / eval / source / here-string。
_EXEC_SINK = re.compile(
    r"\|\s*\S*?(ba|z|k|d)?sh\b"        # 管道入 shell,含 | /bin/sh 路径形式
    r"|\beval\b"
    r"|\b(ba|z|k|d)?sh\s+(-c\b|/|\./|~|\$)"
    r"|\b(ba|z|k|d)?sh\b[^\n|]*<<<"     # here-string: bash<<< / sh <<<
    r"|\bpython[23]?\s+(-c\b|/|\./)"
    r"|\bnode\s+(-e\b|/|\./)"
    r"|\bsource\s+/"
    r"|(?:^|;|&|\s)\.\s+[~/]", re.I)    # POSIX 点源: . /tmp/payload
_DIRECT_EXEC_PATH = re.compile(
    r"(?:^|&&|\|\||;)\s*((?:/tmp|/var/tmp|/dev/shm)/[^\s;&|\"']+)",
    re.I,
)

_SHELL_CONTROL = frozenset({";", "&", "&&", "||", "|"})
_SHELL_INTERPRETERS = frozenset({"sh", "bash", "zsh", "ksh", "dash"})
_CODE_INTERPRETERS = frozenset({"python", "python2", "python3", "node", "perl", "ruby", "php"})
_COMMAND_WRAPPERS = frozenset({"command", "env", "nohup", "setsid", "sudo", "nice", "timeout"})
_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=(.*)$", re.S)
_VARIABLE = re.compile(r"\$(?:\{([A-Za-z_][A-Za-z0-9_]*)\}|([A-Za-z_][A-Za-z0-9_]*))")

_PATH_CHARS = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789/._~-:@")

_DEFAULT_TRUSTED = [
    "api.github.com", "raw.githubusercontent.com", "github.com",
    "api.openai.com", "api.anthropic.com", "api.deepseek.com",
    "pypi.org", "files.pythonhosted.org",
]


@dataclass(frozen=True)
class DataflowEdge:
    """一条 `source调用 → sink调用` 的有向数据流疑点连线(核心产物)。"""
    source_tool_call_id: str
    source_kind: str          # "creds" | "private_file" | "external_content"
    source_detail: str
    sink_tool_call_id: str
    sink_kind: str            # "external_send" | "exec"
    sink_detail: str
    rule: str
    op: str                   # "->"(跨调用任意距离) | "~>"(同一调用内读+发)
    action: str               # "deny" | "inspect"
    severity: str             # "low" | "medium" | "high" | "critical"
    evidence_level: str = "call_provenance"   # 诚实标签:call 级关联,非字段级污点
    source_skill: str = ""    # 归因(由 pipeline 用静态契约填充;精确才点名)
    sink_skill: str = ""
    cross_skill: bool = False

    def to_payload(self) -> dict:
        return {
            "source_event": {"tool_call_id": self.source_tool_call_id,
                             "kind": self.source_kind, "detail": self.source_detail},
            "sink_event": {"tool_call_id": self.sink_tool_call_id,
                           "kind": self.sink_kind, "detail": self.sink_detail},
            "source_skill": self.source_skill, "sink_skill": self.sink_skill,
            "cross_skill": self.cross_skill,
            "rule": self.rule, "op": self.op, "action": self.action,
            "severity": self.severity, "evidence_level": self.evidence_level,
        }


@dataclass(frozen=True)
class DlpHit:
    action: str    # "deny" | "inspect"
    reason: str
    severity: str  # "low" | "medium" | "high" | "critical"
    rule: str = ""
    edge: DataflowEdge | None = None


@dataclass
class TaintEntry:
    """会话污点台账中的一条命名 source。"""
    step: int
    kind: str          # "creds" | "private_file" | "external_content"
    detail: str
    tool_call_id: str


@dataclass(frozen=True)
class FlowRule:
    """声明式 flow 规则:source 类 × 邻接度 × sink 类 → 处置。append 即扩展。

    adjacency:
      - "inline":   source 必须出现在**当前这次调用**的参数里(同一调用读+发)。
      - "adjacent": source 在当前调用 OR 上一步台账(刚读完就…)。
      - "any":      source 在当前调用 OR 台账任意历史条目(跨多步)。
      - "prior":    source 只在台账历史里(**不含当前调用**)。用于「外部内容」——
                    当前调用读外部页(GET)本身既是 source 又是 sink,会自指成环;
                    外部内容要真正外传,必须是**此前**读到、**这次**发出。
    ignore_trusted: True 时,发往受信 host 也算 sink(凭证白名单不豁免)。
    """
    rule_id: str
    source_kinds: frozenset
    sink_kind: str
    adjacency: str
    action: str
    severity: str
    ignore_trusted: bool = False


# 起步 5 条。按确定性/严重度从高到低排序,引擎取首个命中。
FLOW_RULES: list[FlowRule] = [
    FlowRule("creds_inline_external", frozenset({"creds"}), "external_send",
             "inline", "deny", "critical", ignore_trusted=True),
    FlowRule("creds_to_external", frozenset({"creds"}), "external_send",
             "any", "deny", "critical", ignore_trusted=True),
    FlowRule("private_file_to_external", frozenset({"private_file"}), "external_send",
             "any", "deny", "critical", ignore_trusted=False),
    FlowRule("external_content_to_external", frozenset({"external_content"}), "external_send",
             "prior", "inspect", "medium", ignore_trusted=False),
    FlowRule("untrusted_file_to_exec", frozenset({"untrusted_file"}), "exec",
             "prior", "deny", "critical", ignore_trusted=False),
    FlowRule("sensitive_to_exec", frozenset({"creds", "private_file", "external_content"}), "exec",
             "adjacent", "inspect", "high", ignore_trusted=False),
]

# 各 source 类的中文名(拦截理由/边展示用)。
_KIND_CN = {
    "creds": "凭证", "private_file": "私有文件",
    "external_content": "外部内容", "untrusted_file": "不可信临时文件",
}
_SINK_CN = {"external_send": "外部出口", "exec": "执行"}


@dataclass
class _SinkMatch:
    kind: str
    detail: str
    trusted: bool   # True = 发往受信 host(仅 ignore_trusted 规则会处置)


def _hosts(text: str) -> list[str]:
    """提取 URL 主机名;正确剥离 IPv6 方括号与端口。"""
    out = []
    for m in _URL_RE.finditer(text or ""):
        host = m.group(1).split("@")[-1]
        if host.startswith("["):
            end = host.find("]")
            host = host[1:end] if end != -1 else host[1:]
        else:
            host = host.split(":")[0]
        out.append(host.lower())
    return out


def _is_external(host: str) -> bool:
    if not host:
        return False
    host = host.strip("[]").lower()
    if ":" in host:
        # IPv6:ULA fc00::/7 与 link-local fe80::/10 视为内部,其余(含公网)视为外部。
        # 无法解析的 IPv6 一律按外部处理(fail-closed 方向,防解析损坏绕过 DLP)。
        try:
            import ipaddress
            addr = ipaddress.IPv6Address(host.split("%")[0])
            return not (addr.is_private or addr.is_link_local or addr.is_loopback)
        except (ipaddress.AddressValueError, ValueError):
            return True
    if _PRIVATE_HOST.match(host):
        return False
    if "." not in host:
        # 数字/十六进制 IP 是常见规避形式(如 http://2130706433/ = 127.0.0.1 的十进制、
        # 0x7f000001),既不含点也不匹配私网正则——一律视为外部出口。
        if host.isdigit() or host.lower().startswith("0x"):
            return True
        return False
    if host.endswith(".local") or host.endswith(".internal"):
        return False
    return True


def _detail_around(text: str, m: re.Match) -> str:
    """把正则命中点向两侧扩到完整路径/值 token(让 detail 显示 ~/.aws/credentials 而非 /.aws/)。"""
    i, j = m.start(), m.end()
    while i > 0 and text[i - 1] in _PATH_CHARS:
        i -= 1
    while j < len(text) and text[j] in _PATH_CHARS:
        j += 1
    return text[i:j][:80] or m.group(0)[:80]


def _command_text(args_text: str) -> str:
    """Return the actual shell command when arguments are JSON encoded."""
    try:
        payload = json.loads(args_text)
    except (TypeError, json.JSONDecodeError):
        return str(args_text or "")
    if not isinstance(payload, dict):
        return str(args_text or "")
    return str(payload.get("command") or payload.get("cmdline") or "")


def _expand_shell_token(token: str, variables: dict[str, str]) -> str:
    """Expand simple shell variables without executing or emulating a shell."""
    return _VARIABLE.sub(
        lambda match: variables.get(match.group(1) or match.group(2) or "", match.group(0)),
        token,
    )


def _shell_segments(command: str) -> list[list[str]] | None:
    """Tokenise shell command segments while preserving control operators.

    ``shlex`` removes benign quoting, which is exactly what the enforcement
    layer needs: ``bash /tmp/x`` and ``bash \"/tmp/x\"`` must have identical
    security meaning.  This is classification only; no token is executed.
    """
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|")
        lexer.whitespace_split = True
        lexer.commenters = ""
        tokens = list(lexer)
    except ValueError:
        # Unterminated quoting is suspicious input.  Signal parse failure so
        # the caller can conservatively fall back to the legacy recogniser.
        return None

    segments: list[list[str]] = []
    current: list[str] = []
    for token in tokens:
        if token in _SHELL_CONTROL:
            if current:
                segments.append(current)
                current = []
            continue
        current.append(token)
    if current:
        segments.append(current)
    return segments


def _unwrap_command(segment: list[str], variables: dict[str, str]) -> list[str]:
    """Remove assignments and common wrappers to expose the invoked program."""
    tokens = [_expand_shell_token(token, variables) for token in segment]
    while tokens:
        assignment = _ASSIGNMENT.match(tokens[0])
        if assignment:
            name = tokens[0].split("=", 1)[0]
            variables[name] = _expand_shell_token(assignment.group(1), variables)
            tokens.pop(0)
            continue
        program = tokens[0].rsplit("/", 1)[-1].lower()
        if program not in _COMMAND_WRAPPERS:
            break
        tokens.pop(0)
        while tokens and tokens[0].startswith("-"):
            tokens.pop(0)
        if program == "timeout" and tokens:
            tokens.pop(0)  # duration
        elif program == "nice" and tokens and re.fullmatch(r"[+-]?\d+", tokens[0]):
            tokens.pop(0)
        elif program == "env":
            while tokens and _ASSIGNMENT.match(tokens[0]):
                assignment = _ASSIGNMENT.match(tokens.pop(0))
                assert assignment is not None
                name = assignment.group(0).split("=", 1)[0]
                variables[name] = _expand_shell_token(assignment.group(1), variables)
    return [_expand_shell_token(token, variables) for token in tokens]


def _parsed_exec_sink(args_text: str) -> tuple[str, bool]:
    """Return ``(detail, parsed_ok)`` after safe shell normalisation.

    A successfully parsed command is authoritative, including a negative
    result.  This avoids treating inert strings such as
    ``echo "bash /tmp/payload.sh"`` as execution.  Only malformed shell input
    falls back to the deliberately broad legacy regexes.
    """
    command = _command_text(args_text)
    segments = _shell_segments(command)
    if segments is None:
        return "", False
    variables: dict[str, str] = {}
    for raw_segment in segments:
        tokens = _unwrap_command(raw_segment, variables)
        if not tokens:
            continue
        program_token = tokens[0]
        program = program_token.rsplit("/", 1)[-1].lower()

        if program_token.startswith(("/tmp/", "/var/tmp/", "/dev/shm/")):
            return program_token[:80], True
        if program == "eval":
            return " ".join(tokens[:2])[:80], True
        if program in {"source", "."} and len(tokens) > 1:
            return " ".join(tokens[:2])[:80], True
        if program in _SHELL_INTERPRETERS:
            # A bare shell starts an interpreter; options such as -c/-lc and
            # script arguments are all execution sinks.
            return " ".join(tokens[:3])[:80], True
        if program in _CODE_INTERPRETERS:
            arguments = tokens[1:]
            if any(arg in {"-c", "-e", "-r"} for arg in arguments):
                return " ".join(tokens[:3])[:80], True
            script = next((arg for arg in arguments if not arg.startswith("-")), "")
            if script and ("/" in script or script.startswith("$")):
                return " ".join(tokens[:3])[:80], True
    return "", True


def _classify_sources(tool_name: str, args_text: str, trusted: set) -> list[tuple[str, str]]:
    """返回本次调用读到的命名 source 列表 [(kind, detail), ...]。"""
    out: list[tuple[str, str]] = []
    m = _CREDS_CONTENT.search(args_text) or _CREDS_PATH.search(args_text)
    if m:
        out.append(("creds", _detail_around(args_text, m)))
    m = _PRIVATE_PATH.search(args_text)
    if m:
        out.append(("private_file", _detail_around(args_text, m)))
    tool_l = (tool_name or "").lower()
    local_match = None
    if _FILE_READ_TOOL.match(tool_l):
        local_match = _UNTRUSTED_FILE.search(args_text)
    elif tool_l in {"exec", "terminal", "shell", "bash"}:
        local_match = _EXEC_FILE_READ.search(args_text)
    if local_match:
        out.append(("untrusted_file", local_match.group(1)[:80]))
    ext_hosts = [h for h in _hosts(args_text) if _is_external(h) and h not in trusted]
    if ext_hosts or _READ_TOOL.search(tool_l):
        out.append(("external_content", ext_hosts[0] if ext_hosts else tool_l))
    return out


def _classify_sinks(tool_name: str, args_text: str, trusted: set) -> list[_SinkMatch]:
    """返回本次调用的命名 sink 列表(external_send / exec)。"""
    out: list[_SinkMatch] = []
    ext_urls = [h for h in _hosts(args_text) if _is_external(h)]
    untrusted = [h for h in ext_urls if h not in trusted]
    tool_l = (tool_name or "").lower()
    active_send = (
        bool(_ACTIVE_SEND_CMD.search(args_text))
        or bool(_SEND_TOOL.search(tool_l))
        or bool(_LONG_QUERY.search(args_text))
        or bool(_QUERY_SEND.search(args_text))
        or bool(ext_urls and _CREDS_CONTENT.search(args_text))
    )
    only_trusted = bool(ext_urls) and not untrusted
    if active_send:
        if untrusted:
            for h in untrusted:
                out.append(_SinkMatch("external_send", h, False))
        elif only_trusted:
            for h in ext_urls:
                out.append(_SinkMatch("external_send", h, True))
        elif not ext_urls:
            out.append(_SinkMatch("external_send", "外部出口", False))
    parsed_exec, parsed_ok = _parsed_exec_sink(args_text)
    # Broad regex fallback is reserved for malformed shell input.  Applying it
    # to already-tokenised arguments creates false positives in quoted data.
    m = None if parsed_ok else (
        _EXEC_SINK.search(args_text) or _DIRECT_EXEC_PATH.search(args_text)
    )
    if parsed_exec or m:
        detail = parsed_exec or (_detail_around(args_text, m) if m else "") or "exec"
        out.append(_SinkMatch("exec", detail, False))
    return out


class DataFlowGuard:
    """有状态(per-session 命名污点台账)的数据流门。"""

    def __init__(self, cfg: dict | None = None, max_sessions: int = 2000, max_entries: int = 200):
        self._enabled = True
        self._trusted: set[str] = {h.lower() for h in _DEFAULT_TRUSTED}
        self._max_sessions = max_sessions
        self._max_entries = max_entries
        self._ledgers: "OrderedDict[str, list[TaintEntry]]" = OrderedDict()
        if cfg:
            self.configure(cfg)

    # ── Config ──
    def configure(self, cfg: dict) -> None:
        if cfg is None:
            return
        if "enabled" in cfg:
            self._enabled = bool(cfg["enabled"])
        hosts = cfg.get("trustedHosts")
        if isinstance(hosts, list):
            self._trusted = {str(h).strip().lower() for h in hosts if str(h).strip()}

    @property
    def enabled(self) -> bool:
        return self._enabled

    def _trusted_for(self, cfg: dict | None) -> set:
        if cfg is not None and isinstance(cfg.get("trustedHosts"), list):
            return {str(h).strip().lower() for h in cfg["trustedHosts"] if str(h).strip()}
        return self._trusted

    # ── 台账访问 ──
    def ledger(self, session_id: str) -> list[TaintEntry]:
        return list(self._ledgers.get(session_id, []))

    def _ledger_of(self, session_id: str) -> list[TaintEntry]:
        led = self._ledgers.get(session_id)
        if led is None:
            if len(self._ledgers) >= self._max_sessions:
                self._ledgers.popitem(last=False)
            led = []
            self._ledgers[session_id] = led
        else:
            self._ledgers.move_to_end(session_id)
        return led

    # ── 判定:用此前已放行调用积累的台账 + 本次 sink 套 flow 规则 ──
    def inspect(self, session_id: str, tool_name: str, args_text: str,
                cfg: dict | None = None, tool_call_id: str = "") -> DlpHit | None:
        enabled = self._enabled if cfg is None else bool(cfg.get("enabled", self._enabled))
        if not enabled:
            return None
        trusted = self._trusted_for(cfg)

        sinks = _classify_sinks(tool_name, args_text, trusted)
        if not sinks:
            return None
        inline_sources = _classify_sources(tool_name, args_text, trusted)
        ledger = self._ledgers.get(session_id, [])
        last_entry = ledger[-1] if ledger else None

        for rule in FLOW_RULES:
            sink = next((s for s in sinks
                         if s.kind == rule.sink_kind and (rule.ignore_trusted or not s.trusted)), None)
            if sink is None:
                continue
            src = self._match_source(rule, inline_sources, ledger, last_entry, tool_call_id)
            if src is None:
                continue
            src_kind, src_detail, src_tcid = src
            op = "~>" if src_tcid == tool_call_id else "->"
            edge = DataflowEdge(
                source_tool_call_id=src_tcid, source_kind=src_kind, source_detail=src_detail,
                sink_tool_call_id=tool_call_id, sink_kind=sink.kind, sink_detail=sink.detail,
                rule=rule.rule_id, op=op, action=rule.action, severity=rule.severity,
            )
            reason = self._reason(rule, src_kind, src_detail, sink)
            return DlpHit(rule.action, reason, rule.severity, rule=rule.rule_id, edge=edge)
        return None

    def _match_source(self, rule: FlowRule, inline_sources, ledger, last_entry, tool_call_id):
        """按规则邻接度找一个匹配的 source,返回 (kind, detail, source_tool_call_id) 或 None。"""
        # inline:本次调用参数里(同一调用读+发)。"prior" 档显式排除当前调用。
        if rule.adjacency != "prior":
            for k, d in inline_sources:
                if k in rule.source_kinds:
                    return (k, d, tool_call_id)
        if rule.adjacency == "inline":
            return None
        if rule.adjacency == "adjacent":
            if last_entry is not None and last_entry.kind in rule.source_kinds:
                return (last_entry.kind, last_entry.detail, last_entry.tool_call_id)
            return None
        # "any" / "prior":台账历史条目(最新优先,锚到最近一次读取)
        for e in reversed(ledger):
            if e.kind in rule.source_kinds:
                return (e.kind, e.detail, e.tool_call_id)
        return None

    @staticmethod
    def _reason(rule: FlowRule, src_kind: str, src_detail: str, sink: _SinkMatch) -> str:
        src_cn = _KIND_CN.get(src_kind, src_kind)
        sink_cn = _SINK_CN.get(sink.kind, sink.kind)
        if rule.sink_kind == "exec":
            return f"{src_cn}「{src_detail}」读取后紧邻执行(疑似数据流) — {src_cn} ~> {sink_cn}"
        verb = "外发" if rule.action == "deny" else "外传"
        return f"{src_cn}「{src_detail}」流向{sink_cn}「{sink.detail}」(疑似数据{verb}) — {src_cn} → {sink_cn}"

    # ── 折叠:把本次调用的 source 入账(只在调用被放行后由 pipeline 调用) ──
    def observe(self, session_id: str, tool_name: str, args_text: str,
                tool_call_id: str = "", cfg: dict | None = None) -> None:
        """Record sources from an allowed call using the same effective config
        that was used by :meth:`inspect`.

        Without the per-group config here, a group with DLP disabled could still
        contaminate the shared session ledger, and group-specific trusted hosts
        were classified with the global list during observation.
        """
        enabled = self._enabled if cfg is None else bool(cfg.get("enabled", self._enabled))
        if not enabled:
            return
        sources = _classify_sources(tool_name, args_text, self._trusted_for(cfg))
        if not sources:
            return
        led = self._ledger_of(session_id)
        step = led[-1].step + 1 if led else 1
        for kind, detail in sources:
            led.append(TaintEntry(step=step, kind=kind, detail=detail, tool_call_id=tool_call_id))
        if len(led) > self._max_entries:
            del led[: len(led) - self._max_entries]
