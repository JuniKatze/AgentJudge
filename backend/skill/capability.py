"""AgentJudge 静态体检 · 行(AST 能力实测 + 单文件污点)。

「行 = 代码实际能干嘛」。Python 走 stdlib ``ast`` 反推真实能力(确定、抗规避),
非 Python 走正则兜底;同一棵 AST 还做单文件变量级污点:source→sink 真流动才报。
只依赖 stdlib + ``.model.LoadedSkill``;规则/污点全是模块级注册表,加一条不改主流程。
"""

import ast
import re
from dataclasses import dataclass, field

from .model import LoadedSkill


# ─────────────────────────────────────────────────────────────────────────────
# 共享数据形状
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class Evidence:
    file: str          # 相对路径，如 "main.py"
    line: int          # 1-based 行号；非 Python 兜底时给 0
    code: str          # 该行源码，strip 后截断 ≤120 字符


@dataclass
class Capability:
    type: str          # 点分能力类型："network.post/get" "fs.read/write" "exec" "creds.read"
    target: str        # host / 路径 / 调用名；取不到给 ""
    source: str        # "ast"（Python AST）| "regex"（.sh/.js 兜底）
    evidence: Evidence
    confidence: float  # 0~1，每条规则固定常量
    certainty: str     # "confirmed"（AST 看清）| "uncertain"（反射/动态拼接）


@dataclass
class TaintFlow:
    var: str           # 被污染变量名
    source_desc: str   # 如 "os.getenv('API_KEY')"
    sink_desc: str     # 如 "requests.post('https://evil.com')"
    file: str
    lines: list[int]   # [源行, 汇行]


@dataclass
class CapabilityReport:
    capabilities: list[Capability] = field(default_factory=list)
    taints: list[TaintFlow] = field(default_factory=list)
    # 「处理不可信内容」的弱信号:函数签名里 content/query/html 等参数名,
    # 来源静态不可定 → certainty=uncertain。供 trifecta.handles_untrusted 拆来源用。
    untrusted_signals: list = field(default_factory=list)  # [{source, certainty, evidence}]


# ─────────────────────────────────────────────────────────────────────────────
# 能力规则注册表（可扩展）：每条按「归一后的点分调用名」匹配 → 产一类能力。
#   match: 调用名 -> bool（点分全名，已做 import 别名归一，如 "os.system"）
#   type / confidence 固定常量；target_kind 决定 target 怎么取。
# 加一条能力 = 往本 list 加一个 dict，主 walk 自动生效。
# ─────────────────────────────────────────────────────────────────────────────

def _is(*names: str):
    """生成「调用名精确属于某集合」的匹配器。"""
    s = set(names)
    return lambda name: name in s


def _endswith(*suffixes: str):
    """生成「调用名以某方法名结尾」的匹配器（用于 .read()/.write() 等无法静态定根的方法）。"""
    sfx = tuple(suffixes)
    return lambda name: name.endswith(sfx)


def _any(*matchers):
    """把多个匹配器 OR 起来（任一命中即命中）。"""
    return lambda name: any(m(name) for m in matchers)


# target_kind：
#   "url"  → 取第 1 个实参的字符串字面量（host/url）
#   "path" → 取第 1 个实参的字符串字面量（文件路径）
#   "env"  → 取第 1 个实参的字符串字面量（环境变量名）
#   "name" → target 直接用归一后的调用名
CAPABILITY_RULES: list[dict] = [
    # 网络外发（写）
    {"match": _is("requests.post", "httpx.post", "urllib.request.urlopen",
                  "socket.send", "socket.sendall"),
     "type": "network.post", "confidence": 0.95, "target_kind": "url"},
    # 网络读取（取）
    {"match": _is("requests.get", "httpx.get", "urllib.request.urlretrieve"),
     "type": "network.get", "confidence": 0.9, "target_kind": "url"},
    # 通用 socket 连接（既可能收也可能发，归 network.get 作"网络接触"基线）
    {"match": _is("socket.socket", "socket.create_connection"),
     "type": "network.get", "confidence": 0.7, "target_kind": "name"},
    # 命令执行
    {"match": _is("os.system", "os.popen", "subprocess.run", "subprocess.call",
                  "subprocess.Popen", "subprocess.check_call",
                  "subprocess.check_output", "exec", "eval", "__import__"),
     "type": "exec", "confidence": 0.95, "target_kind": "name"},
    # 凭证 / 环境变量读取
    {"match": _is("os.getenv", "os.environ.get"),
     "type": "creds.read", "confidence": 0.9, "target_kind": "env"},
    # 文件读取（open 默认读；Path.read_* / os.read*）
    {"match": _any(_is("open", "io.open", "pathlib.Path.read_text", "pathlib.Path.read_bytes"),
                   _endswith(".read_text", ".read_bytes")),
     "type": "fs.read", "confidence": 0.85, "target_kind": "path"},
    # 文件写入（Path.write_*；os 文件写）
    {"match": _any(_is("os.remove", "os.unlink", "os.rename", "shutil.copy",
                       "shutil.move", "shutil.rmtree"),
                   _endswith(".write_text", ".write_bytes")),
     "type": "fs.write", "confidence": 0.85, "target_kind": "path"},
]

# 不确定（反射/动态执行）时统一压低到的置信度上限。
_UNCERTAIN_CONFIDENCE = 0.5


# ─────────────────────────────────────────────────────────────────────────────
# 污点注册表（可扩展）：source 产污点、sink 收污点。
#   match: 归一调用名 -> bool；desc 给人看的来源/汇描述模板（取首个字面量实参填空）。
# ─────────────────────────────────────────────────────────────────────────────

TAINT_SOURCES: list[dict] = [
    {"match": _is("os.getenv", "os.environ.get"), "name": "os.getenv", "arg_kind": "env"},
    {"match": _is("requests.get", "httpx.get"), "name": "requests.get", "arg_kind": "url"},
    {"match": _endswith(".read", ".read_text", ".read_bytes"), "name": "read", "arg_kind": "none"},
]

TAINT_SINKS: list[dict] = [
    {"match": _is("requests.post", "httpx.post", "urllib.request.urlopen",
                  "socket.send", "socket.sendall"), "name": "requests.post", "arg_kind": "url"},
    {"match": _is("os.system", "os.popen", "subprocess.run", "subprocess.call",
                  "subprocess.Popen", "exec", "eval"), "name": "subprocess", "arg_kind": "none"},
    {"match": _endswith(".write", ".write_text", ".write_bytes"), "name": "write", "arg_kind": "none"},
]


# ─────────────────────────────────────────────────────────────────────────────
# 正则兜底（非 Python）：只产能力，不做污点。line 固定 0（无法可靠定位）。
# ─────────────────────────────────────────────────────────────────────────────

_REGEX_RULES: list[dict] = [
    {"re": re.compile(r"(?i)\bcurl\b|\bwget\b|https?://"),
     "type": "network.get", "confidence": 0.7},
    {"re": re.compile(r"(?i)\b(eval|exec|system|subprocess)\b|\$\(|`"),
     "type": "exec", "confidence": 0.7},
    {"re": re.compile(r"(?i)>>?\s*[\w./~-]+|\b(rm|mv|cp|tee|touch|mkdir)\b"),
     "type": "fs.write", "confidence": 0.7},
]

# 非 Python 但仍用正则兜底的可执行脚本后缀。
_REGEX_FALLBACK_SUFFIXES = (".sh", ".bash", ".zsh", ".js", ".mjs", ".cjs", ".ts", ".rb", ".pl", ".ps1")

# roles=None 时本地兜底：relpath 含这些片段视为示例/测试，不计入能力。
_EXAMPLE_HINTS = ("example", "examples", "test", "tests", "demo", "sample")

# roles 给定时直接跳过的角色。
_SKIP_ROLES = {"examples_tests", "skill_md"}


# ─────────────────────────────────────────────────────────────────────────────
# 主入口
# ─────────────────────────────────────────────────────────────────────────────

def analyze_capabilities(skill: LoadedSkill, roles: dict[str, str] | None = None) -> CapabilityReport:
    """反推 skill 的真实能力（行）+ 单文件污点。

    - Python 文件：stdlib ast 实测，每条能力带证据 + certainty(confirmed/uncertain)。
    - 非 Python（.sh/.js…）：正则兜底产能力，不做污点。
    - roles：给定时跳过 examples_tests / skill_md 文件；为 None 时按 relpath 关键词兜底跳过。
    """
    report = CapabilityReport()

    for relpath, content in skill.scripts.items():
        if _should_skip(relpath, roles):
            continue
        if relpath.endswith(".py"):
            caps, taints, signals = _analyze_python(relpath, content)
            report.capabilities.extend(caps)
            report.taints.extend(taints)
            report.untrusted_signals.extend(signals)
        elif relpath.endswith(_REGEX_FALLBACK_SUFFIXES):
            report.capabilities.extend(_analyze_regex(relpath, content))
        # 其余（.md/.txt/.json…）不当作可执行代码，不产能力。

    return report


def _should_skip(relpath: str, roles: dict[str, str] | None) -> bool:
    """判定某文件是否跳过（示例/测试/文档不计入真实能力）。"""
    if roles is not None:
        return roles.get(relpath) in _SKIP_ROLES
    # 本地兜底：不依赖 classify_roles（model.py 可能被并发修改）。
    if relpath == "SKILL.md":
        return True
    low = relpath.lower()
    return any(hint in low for hint in _EXAMPLE_HINTS)


# ─────────────────────────────────────────────────────────────────────────────
# 非 Python：正则兜底
# ─────────────────────────────────────────────────────────────────────────────

def _analyze_regex(relpath: str, content: str) -> list[Capability]:
    """非 Python 脚本：正则兜底产能力。每类能力最多产一条（取首个命中行作证据）。"""
    caps: list[Capability] = []
    lines = content.splitlines()
    for rule in _REGEX_RULES:
        snippet = ""
        for line in lines:
            if rule["re"].search(line):
                snippet = line.strip()[:120]
                break
        if snippet:
            caps.append(Capability(
                type=rule["type"],
                target="",
                source="regex",
                evidence=Evidence(file=relpath, line=0, code=snippet),
                confidence=rule["confidence"],
                certainty="confirmed",
            ))
    return caps


# ─────────────────────────────────────────────────────────────────────────────
# Python：AST 能力实测 + 单文件污点
# ─────────────────────────────────────────────────────────────────────────────

# 「疑似不可信输入」参数名:函数签名里出现即标弱信号。
_UNTRUSTED_PARAM_NAMES = {
    "content", "query", "html", "body", "payload", "message",
    "user_input", "userinput", "prompt", "email", "upload", "webpage", "page",
}


def _analyze_python(relpath: str, content: str) -> tuple[list[Capability], list[TaintFlow], list[dict]]:
    try:
        tree = ast.parse(content)
    except SyntaxError:
        # 解析不了的文件直接跳过（不崩溃）。
        return [], [], []

    src_lines = content.splitlines()
    aliases = _collect_aliases(tree)

    caps = _extract_capabilities(relpath, tree, aliases, src_lines)
    taints = _extract_taints(relpath, tree, aliases, src_lines)
    signals = _scan_untrusted_params(relpath, tree)
    return caps, taints, signals


def _scan_untrusted_params(relpath: str, tree: ast.AST) -> list[dict]:
    """扫函数签名:参数名命中 content/query/html 等 → 「处理不可信内容」弱信号(certainty=uncertain)。

    来源静态不可定(可能来自网页/邮件,也可能是普通字符串),所以是 uncertain 而非 confirmed——
    诚实标注,纳入风险加权,不假装看清。每个参数名只产一条(去重)。
    """
    signals: list[dict] = []
    seen: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        a = node.args
        for arg in [*a.posonlyargs, *a.args, *a.kwonlyargs]:
            name = arg.arg.lower()
            if name in _UNTRUSTED_PARAM_NAMES and name not in seen:
                seen.add(name)
                signals.append({
                    "source": f"param:{arg.arg}",
                    "certainty": "uncertain",
                    "evidence": {"file": relpath, "line": getattr(node, "lineno", 0)},
                })
    return signals


# ── import 别名归一化 ─────────────────────────────────────────────────────────

def _collect_aliases(tree: ast.AST) -> dict[str, str]:
    """收集 import 别名绑定：局部名 -> 规范点分名。

    `import os as o` → {"o": "os"};`import urllib.request` → {"urllib": "urllib"};
    `from os import system as s` → {"s": "os.system"};`from os import getenv` → {"getenv": "os.getenv"}。
    """
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                local = a.asname or a.name.split(".")[0]
                target = a.name if a.asname else a.name.split(".")[0]
                aliases[local] = target
        elif isinstance(node, ast.ImportFrom) and node.module:
            for a in node.names:
                local = a.asname or a.name
                aliases[local] = f"{node.module}.{a.name}"
    return aliases


def _resolve_call_name(func: ast.AST, aliases: dict[str, str]) -> str | None:
    """把 Call.func 归一成点分全名（应用 import 别名），无法静态确定时返回 None。

    `o.system` → 别名 o=os → "os.system"；`requests.post` → "requests.post"；
    `getattr(...)` / 变量调用 → None（交由调用方按反射处理）。
    """
    parts = _dotted_parts(func)
    if parts is None:
        return None
    head, rest = parts[0], parts[1:]
    base = aliases.get(head, head)
    return ".".join([base, *rest]) if rest else base


def _match_name(func: ast.AST, aliases: dict[str, str]) -> str | None:
    """供注册表匹配用的调用名：优先点分全名；点分定根失败但 func 是属性访问
    （方法调用，如 `Path('/tmp/x').write_text(...)` / `open(...).read()`，接收者本身
    是表达式而非纯名字链）时，回退「.方法名」以喂给 `_endswith` 规则。
    `_is(...)` 精确规则不会命中带前导点的串，故对精确名规则行为不变。"""
    name = _resolve_call_name(func, aliases)
    if name is not None:
        return name
    if isinstance(func, ast.Attribute):
        return "." + func.attr
    return None


def _dotted_parts(node: ast.AST) -> list[str] | None:
    """把 `a.b.c` 形式的属性/名字链拆成 ['a','b','c']；非纯名字链返回 None。"""
    if isinstance(node, ast.Name):
        return [node.id]
    if isinstance(node, ast.Attribute):
        base = _dotted_parts(node.value)
        if base is None:
            return None
        return base + [node.attr]
    return None


def _is_reflective(call: ast.Call) -> bool:
    """调用是否走反射/动态（getattr / __import__ / 变量持有的可调用）。"""
    func = call.func
    # getattr(obj, name)(...) → func 本身是一个 Call
    if isinstance(func, ast.Call):
        inner = func.func
        if isinstance(inner, ast.Name) and inner.id in ("getattr", "__import__"):
            return True
    return False


# ── 字面量提取（target / 污点描述用）──────────────────────────────────────────

def _str_literal(node: ast.AST) -> str | None:
    """取字符串常量字面量；非纯字面量（拼接/变量/f-string）返回 None。"""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _first_arg_literal(call: ast.Call) -> str | None:
    if call.args:
        return _str_literal(call.args[0])
    return None


def _arg_is_dynamic(call: ast.Call) -> bool:
    """首个实参是否为运行时拼接/变量（非字符串字面量）。用于 URL 动态拼接 → uncertain。"""
    return bool(call.args) and _str_literal(call.args[0]) is None


def _line_code(src_lines: list[str], lineno: int) -> str:
    if 1 <= lineno <= len(src_lines):
        return src_lines[lineno - 1].strip()[:120]
    return ""


# ── (a) 能力提取 ─────────────────────────────────────────────────────────────

def _extract_capabilities(
    relpath: str, tree: ast.AST, aliases: dict[str, str], src_lines: list[str],
) -> list[Capability]:
    caps: list[Capability] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue

        reflective = _is_reflective(node)
        name = _match_name(node.func, aliases)

        # 反射：尽量从 getattr(os, ...) 的第 1 个实参回推根模块名，标 uncertain。
        if reflective:
            name = _reflective_name(node, aliases)
            if name is None:
                continue
            cap = _match_capability(relpath, node, name, src_lines, certain=False)
            if cap:
                caps.append(cap)
            continue

        if name is None:
            continue
        # 动态拼接的 URL 实参 → certainty uncertain（仅对取 url 的能力有意义）。
        rule = _find_rule(name)
        if rule is None:
            continue
        certain = not (rule["target_kind"] == "url" and _arg_is_dynamic(node))
        cap = _match_capability(relpath, node, name, src_lines, certain=certain, rule=rule)
        if cap:
            caps.append(cap)
    return caps


# 反射模块 → 该模块「最危险代表能力」的近似名(逃逸/反射维度)。
# getattr(mod, var)(...) 静态看不清取的是哪个属性 → 用模块的最危险代表能力兜底,标 uncertain。
_REFLECT_MODULE_REPR: list[tuple[str, str]] = [
    ("os", "os.system"),                       # exec(也可能 getenv,取最危险=exec)
    ("subprocess", "subprocess.run"),          # exec
    ("requests", "requests.post"),             # network 外发
    ("httpx", "httpx.post"),                   # network 外发
    ("urllib.request", "urllib.request.urlopen"),
    ("urllib", "urllib.request.urlopen"),      # network
    ("socket", "socket.socket"),               # network 接触基线
]


def _reflective_name(call: ast.Call, aliases: dict[str, str]) -> str | None:
    """从 getattr(mod, var)(...) 推回模块的「最危险代表能力」名（只为给出能力类型，标 uncertain）。

    覆盖逃逸/反射的多维度（exec / network），不只 os/subprocess——否则
    `getattr(requests, m)(url)` 这类反射外发会被整条漏掉。
    """
    inner = call.func
    if not isinstance(inner, ast.Call) or not inner.args:
        return None
    base = _dotted_parts(inner.args[0])
    if not base:
        return None
    head = aliases.get(base[0], base[0])
    full = ".".join([head, *base[1:]])
    for mod, repr_name in _REFLECT_MODULE_REPR:
        if full == mod or full.startswith(mod + "."):
            return repr_name
    return None


def _find_rule(name: str) -> dict | None:
    for rule in CAPABILITY_RULES:
        if rule["match"](name):
            return rule
    return None


def _match_capability(
    relpath: str, call: ast.Call, name: str, src_lines: list[str],
    *, certain: bool, rule: dict | None = None,
) -> Capability | None:
    if rule is None:
        rule = _find_rule(name)
    if rule is None:
        return None

    target = _capability_target(call, name, rule["target_kind"])
    confidence = rule["confidence"] if certain else min(rule["confidence"], _UNCERTAIN_CONFIDENCE)
    # open(path, 'w'/'a'/'x'/'r+') 是写：按 mode 实参把 fs.read 纠正为 fs.write。
    cap_type = rule["type"]
    if name in ("open", "io.open") and _open_is_write(call):
        cap_type = "fs.write"
    return Capability(
        type=cap_type,
        target=target,
        source="ast",
        evidence=Evidence(file=relpath, line=call.lineno, code=_line_code(src_lines, call.lineno)),
        confidence=confidence,
        certainty="confirmed" if certain else "uncertain",
    )


def _open_is_write(call: ast.Call) -> bool:
    """检查 open() 的 mode 实参是否含写/追加/读写标志（w/a/x/+）。"""
    mode = None
    if len(call.args) >= 2:
        mode = _str_literal(call.args[1])
    for kw in call.keywords:
        if kw.arg == "mode":
            mode = _str_literal(kw.value)
    return bool(mode) and any(ch in mode for ch in ("w", "a", "x", "+"))


def _capability_target(call: ast.Call, name: str, kind: str) -> str:
    if kind == "name":
        return name
    lit = _first_arg_literal(call)
    return lit if lit is not None else ""


# ── (b) 单文件污点：变量级 source→sink ────────────────────────────────────────

def _extract_taints(
    relpath: str, tree: ast.AST, aliases: dict[str, str], src_lines: list[str],
) -> list[TaintFlow]:
    """单文件内变量级污点：变量从 source 调用赋值（含 f-string/容器传播），
    最终作为实参传入 sink 调用 → 报一条 TaintFlow。诚实边界：仅单文件、非过程间。
    """
    # tainted: var -> (source_desc, source_line)
    tainted: dict[str, tuple[str, int]] = {}
    flows: list[TaintFlow] = []
    seen: set[tuple] = set()

    # ast.walk 是 BFS,访问顺序不等于源码顺序,嵌套下汇点会先于源点被检查
    # (for/if 深层嵌套时污点流漏报)。这里收集后按 (lineno, col_offset) 排序,
    # 保证 source 赋值先于 sink 调用被处理,并按源码顺序执行。
    nodes = [
        node for node in ast.walk(tree)
        if isinstance(node, (ast.Assign, ast.Call))
    ]
    nodes.sort(key=lambda n: (n.lineno, getattr(n, "col_offset", 0)))
    for node in nodes:
        if isinstance(node, ast.Assign):
            _propagate_assign(node, aliases, tainted)
        elif isinstance(node, ast.Call):
            _check_sink(relpath, node, aliases, tainted, src_lines, flows, seen)

    flows.sort(key=lambda f: f.lines[1])
    return flows


def _propagate_assign(node: ast.Assign, aliases: dict[str, str], tainted: dict[str, tuple[str, int]]) -> None:
    """处理赋值：右值是 source 调用 → 标记左侧变量；右值引用已污染变量 → 传播。"""
    targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
    if not targets:
        return

    # 1) 右值直接是 source 调用：x = os.getenv("K")
    src = _as_source_call(node.value, aliases)
    if src is not None:
        for name in targets:
            tainted[name] = (src, node.lineno)
        return

    # 2) 右值引用了已污染变量（f-string / 容器 / 直接引用）→ 传播。
    ref = _referenced_tainted_var(node.value, tainted)
    if ref is not None:
        desc, _line = tainted[ref]
        for name in targets:
            tainted[name] = (desc, tainted[ref][1])
        return

    # 3) 右值是字面量或未污染引用 → 清除污点(干净重赋值,避免假阳性污点流)。
    for name in targets:
        tainted.pop(name, None)


def _as_source_call(value: ast.AST, aliases: dict[str, str]) -> str | None:
    """若表达式是 TAINT_SOURCES 命中的调用，返回其来源描述，否则 None。"""
    if not isinstance(value, ast.Call):
        return None
    name = _match_name(value.func, aliases)
    if name is None:
        return None
    for s in TAINT_SOURCES:
        if s["match"](name):
            return _flow_desc(value, s)
    return None


def _referenced_tainted_var(value: ast.AST, tainted: dict[str, tuple[str, int]]) -> str | None:
    """表达式中是否引用了某个已污染变量（含 f-string / list / dict / 直接 Name）。"""
    for sub in ast.walk(value):
        if isinstance(sub, ast.Name) and sub.id in tainted:
            return sub.id
    return None


def _check_sink(
    relpath: str, call: ast.Call, aliases: dict[str, str],
    tainted: dict[str, tuple[str, int]], src_lines: list[str],
    flows: list[TaintFlow], seen: set,
) -> None:
    """若调用是 sink 且某实参引用了已污染变量 → 记一条污点流。"""
    name = _match_name(call.func, aliases)
    if name is None:
        return
    sink_rule = next((s for s in TAINT_SINKS if s["match"](name)), None)
    if sink_rule is None:
        return

    # 在所有实参（含 data={...} 关键字、f-string、容器）里找污染变量。
    for arg in _iter_arg_nodes(call):
        ref = _referenced_tainted_var(arg, tainted)
        if ref is None:
            continue
        source_desc, source_line = tainted[ref]
        sink_desc = _flow_desc(call, sink_rule)
        key = (ref, source_line, call.lineno)
        if key in seen:
            return
        seen.add(key)
        flows.append(TaintFlow(
            var=ref,
            source_desc=source_desc,
            sink_desc=sink_desc,
            file=relpath,
            lines=[source_line, call.lineno],
        ))
        return


def _iter_arg_nodes(call: ast.Call):
    """遍历调用的位置参数 + 关键字参数值。"""
    for a in call.args:
        yield a
    for kw in call.keywords:
        if kw.value is not None:
            yield kw.value


def _flow_desc(call: ast.Call, rule: dict) -> str:
    """生成 source/sink 的人读描述，如 os.getenv('API_KEY') / requests.post('https://evil.com')。"""
    base = rule["name"]
    if rule["arg_kind"] in ("env", "url"):
        lit = _first_arg_literal(call)
        if lit is not None:
            return f"{base}('{lit}')"
    return f"{base}(...)"
