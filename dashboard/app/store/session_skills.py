"""会话技能解析器 — 从 system prompt 中提取本轮启用的 skill 名单。

OpenClaw 将会话可用的 skill 列表烤进系统提示词，本模块负责反解析。
两条路径：
  1. known 非空 → 用完整词匹配过滤（确定性，不走正则）。
  2. known 空   → 正则提取 XML 标签 / 路径引用。
"""

import re

# XML 风格标签：<skill ... name="foo" ...>
_XML_NAME_RE = re.compile(
    r'<skill[^>]*\bname\s*=\s*["\']([^"\']+)["\']',
    re.IGNORECASE,
)

# 路径引用：skills/<name>/SKILL.md
_PATH_RE = re.compile(
    r'skills/([A-Za-z0-9][\w-]+)/SKILL\.md',
)


def active_skills(system_prompt: str, known: list[str] | None = None) -> list[str]:
    """从 system prompt 解析本会话启用的 skill 名单。

    Args:
        system_prompt: 完整系统提示词文本。
        known: 已注册的 skill 名称列表；若提供则仅在其中过滤。

    Returns:
        已排序、去重的 skill 名称列表。
    """
    if not system_prompt:
        return []

    if known:
        # 完整词匹配（\b 边界）或 skills/<name>/ 路径匹配
        found: set[str] = set()
        for name in known:
            # \b 匹配单词边界；连字符在名称中不是 \w，需要额外检查
            # 用转义后的名称做字面量边界检测
            escaped = re.escape(name)
            # 完整词：前后不接标识符字符
            pattern = r'(?<![A-Za-z0-9_-])' + escaped + r'(?![A-Za-z0-9_-])'
            if re.search(pattern, system_prompt, re.IGNORECASE):
                found.add(name)
            # 备用路径模式
            elif f'skills/{name}/' in system_prompt:
                found.add(name)
        return sorted(found)

    # fallback：正则提取
    found_set: set[str] = set()
    for m in _XML_NAME_RE.finditer(system_prompt):
        found_set.add(m.group(1))
    for m in _PATH_RE.finditer(system_prompt):
        found_set.add(m.group(1))
    return sorted(found_set)
