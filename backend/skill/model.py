"""Skill 目录加载器 — 将磁盘上的 skill 目录解析为结构化对象。"""

import hashlib
from dataclasses import dataclass, field
from pathlib import Path

# 单个文件内容上限：200 KB
_MAX_FILE_BYTES = 200 * 1024

# 递归遍历时跳过的目录名
_SKIP_DIRS = {".git", "__pycache__"}


@dataclass
class LoadedSkill:
    name: str
    root: Path
    skill_md: str           # SKILL.md 全文（含 frontmatter + 正文）
    description: str        # frontmatter 中的 description 字段
    scripts: dict[str, str] # relpath -> 文件内容（非 SKILL.md 的文本文件）
    files: list[str]        # 所有已收录文件的相对路径（有序）
    package_hash: str       # 所有文本文件内容的 sha256


def _parse_frontmatter(text: str) -> dict[str, str]:
    """从 SKILL.md 文本中提取 YAML frontmatter 的简单 key: value 对。"""
    lines = text.splitlines()
    result: dict[str, str] = {}
    if not lines or lines[0].strip() != "---":
        return result
    for line in lines[1:]:
        stripped = line.strip()
        if stripped == "---":
            break
        if ":" in stripped:
            key, _, val = stripped.partition(":")
            result[key.strip()] = val.strip()
    return result


def _collect_text_files(root: Path) -> dict[str, str]:
    """递归收集目录下所有可读 UTF-8 文本文件，返回 {relpath: content}。"""
    collected: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        # 跳过目录
        if path.is_dir():
            continue
        # 跳过特定目录下的文件
        if any(part in _SKIP_DIRS for part in path.parts):
            continue
        rel = path.relative_to(root).as_posix()
        try:
            raw = path.read_bytes()
            if len(raw) > _MAX_FILE_BYTES:
                raw = raw[:_MAX_FILE_BYTES]
            content = raw.decode("utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        collected[rel] = content
    return collected


def load_skill(root: Path) -> LoadedSkill:
    """将 root 目录加载为 LoadedSkill 对象。"""
    all_files = _collect_text_files(root)

    skill_md_text = all_files.get("SKILL.md", "")
    fm = _parse_frontmatter(skill_md_text)
    name = fm.get("name") or root.name
    description = fm.get("description", "")

    scripts = {rel: content for rel, content in all_files.items() if rel != "SKILL.md"}
    files = sorted(all_files.keys())
    pkg_hash = _compute_hash(all_files)

    return LoadedSkill(
        name=name,
        root=root,
        skill_md=skill_md_text,
        description=description,
        scripts=scripts,
        files=files,
        package_hash=pkg_hash,
    )


def _compute_hash(all_files: dict[str, str]) -> str:
    """对所有文件按 relpath 排序后计算 sha256，保证稳定性。"""
    h = hashlib.sha256()
    for rel in sorted(all_files.keys()):
        h.update(rel.encode("utf-8"))
        h.update(b"\n")
        h.update(all_files[rel].encode("utf-8"))
    return h.hexdigest()


def package_hash(root: Path) -> str:
    """直接从磁盘计算 skill 目录的包哈希（不构造 LoadedSkill）。"""
    return _compute_hash(_collect_text_files(root))


# ── classify_roles 常量（可扩展：加一条 = 加一个条目）──────────────────────────

# 路径段或文件名中含以下任意词（不区分大小写）→ examples_tests
_EXAMPLE_TEST_TOKENS: frozenset[str] = frozenset(
    {"example", "examples", "test", "tests", "demo", "sample"}
)

# 这些后缀视为配置文件
_CONFIG_SUFFIXES: frozenset[str] = frozenset(
    {".json", ".yaml", ".yml", ".toml", ".ini", ".cfg"}
)

# 这些后缀的文件视为可执行脚本
_SCRIPT_SUFFIXES: frozenset[str] = frozenset(
    {".py", ".sh", ".js", ".ts", ".rb", ".go", ".bash"}
)


def analyzable_implementation_files(
    skill: LoadedSkill, roles: dict[str, str] | None = None
) -> list[str]:
    """Return package-owned executable sources that static analysis can inspect.

    A documentation-only Skill can still invoke host tools, but the absence of
    package-owned source must not be interpreted as proof that its declaration
    disagrees with an implementation that is not present in the package.
    """
    roles = roles or classify_roles(skill)
    files: list[str] = []
    for relpath in skill.files:
        filename = relpath.replace("\\", "/").rsplit("/", 1)[-1].lower()
        suffix = "." + filename.rsplit(".", 1)[1] if "." in filename else ""
        if suffix in _SCRIPT_SUFFIXES and roles.get(relpath) in {"entry", "helper"}:
            files.append(relpath)
    return files


def classify_roles(skill: LoadedSkill) -> dict[str, str]:
    """将 skill.files 中每条 relpath 映射到文件角色。

    返回值中每个键对应以下角色之一：
      'skill_md'       — SKILL.md 本身（声明源）
      'examples_tests' — 示例 / 测试 / demo 文件（不进能力契约）
      'config'         — 配置文件（参与 uncertain 判断）
      'entry'          — 顶层可执行脚本（直接入口）
      'helper'         — 子目录脚本或其余文本（兜底）
    检查顺序从最具体到最宽泛，越前的规则优先级越高。
    """
    result: dict[str, str] = {}
    for relpath in skill.files:
        result[relpath] = _classify_single(relpath)
    return result


def _classify_single(relpath: str) -> str:
    """对单条 relpath 判定角色（供 classify_roles 内部调用）。"""
    # 1. SKILL.md 固定为声明源
    if relpath == "SKILL.md":
        return "skill_md"

    # 路径各部分（段名 + 文件名，均小写）用于后续匹配
    parts_lower = [p.lower() for p in relpath.replace("\\", "/").split("/")]
    filename_lower = parts_lower[-1]

    # 2. 路径任意段或文件名（含后缀去掉后的 stem）包含示例/测试关键词（子串匹配）
    stem_lower = filename_lower.rsplit(".", 1)[0] if "." in filename_lower else filename_lower
    # 把目录段 + 文件 stem 合并成待检串列表
    segments_to_check = parts_lower[:-1] + [stem_lower]
    if any(tok in seg for seg in segments_to_check for tok in _EXAMPLE_TEST_TOKENS):
        return "examples_tests"

    # 3. 配置文件：按后缀或文件名模式
    suffix = ("." + filename_lower.rsplit(".", 1)[1]) if "." in filename_lower else ""
    if suffix in _CONFIG_SUFFIXES:
        return "config"
    # requirements*.txt 或 manifest*
    if filename_lower.startswith("requirements") and filename_lower.endswith(".txt"):
        return "config"
    if filename_lower.startswith("manifest"):
        return "config"

    # 4. 可执行脚本：顶层 → entry，子目录 → helper
    if suffix in _SCRIPT_SUFFIXES:
        is_toplevel = "/" not in relpath.replace("\\", "/")
        return "entry" if is_toplevel else "helper"

    # 5. 其余文本（README.md 等）→ helper（兜底）
    return "helper"


def loaded_skill_from_files(name: str, files: dict[str, str]) -> LoadedSkill:
    """从内存中的 {relpath: content}（如经 agent pointer 同步而来）构造 LoadedSkill。

    哈希算法与磁盘 load_skill 完全一致,保证「同步来的」与「本地扫的」契约可比对。
    超限文件按同样规则截断。root 用合成路径(同步来源无磁盘路径)。"""
    norm: dict[str, str] = {}
    for rel, content in files.items():
        if not isinstance(content, str):
            continue
        b = content.encode("utf-8")
        if len(b) > _MAX_FILE_BYTES:
            content = b[:_MAX_FILE_BYTES].decode("utf-8", "ignore")
        norm[str(rel)] = content

    skill_md_text = norm.get("SKILL.md", "")
    fm = _parse_frontmatter(skill_md_text)
    resolved_name = fm.get("name") or name
    description = fm.get("description", "")
    scripts = {rel: c for rel, c in norm.items() if rel != "SKILL.md"}
    return LoadedSkill(
        name=resolved_name,
        root=Path(name),
        skill_md=skill_md_text,
        description=description,
        scripts=scripts,
        files=sorted(norm.keys()),
        package_hash=_compute_hash(norm),
    )
