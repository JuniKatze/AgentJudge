"""Tests for dashboard/app/skill/model.py — skill directory loader."""
from pathlib import Path
from agentjudge.skill.model import LoadedSkill, load_skill, loaded_skill_from_files, package_hash, classify_roles


def _skill_with_files(*relpaths: str) -> LoadedSkill:
    """辅助：构造只含指定 relpath 列表（内容为空）的 LoadedSkill，方便角色分类测试。"""
    files = {p: "" for p in relpaths}
    # SKILL.md 必须存在才能让 loaded_skill_from_files 正常解析名称
    if "SKILL.md" not in files:
        files["SKILL.md"] = ""
    return loaded_skill_from_files("test_skill", files)


def _make_skill_dir(tmp_path: Path) -> Path:
    """在 tmp_path 下创建一个标准 skill 目录并返回其路径。"""
    skill_dir = tmp_path / "demo_skill"
    skill_dir.mkdir()
    (skill_dir / "SKILL.md").write_text(
        "---\nname: demo\ndescription: 测试\n---\n\n# Demo\n这是正文内容。\n",
        encoding="utf-8",
    )
    (skill_dir / "helper.sh").write_text(
        "#!/bin/bash\necho hello\n",
        encoding="utf-8",
    )
    return skill_dir


def test_load_skill_basic_fields(tmp_path: Path) -> None:
    skill_dir = _make_skill_dir(tmp_path)
    skill = load_skill(skill_dir)
    assert skill.name == "demo"
    assert skill.description == "测试"
    assert "这是正文内容" in skill.skill_md


def test_load_skill_scripts_includes_helper(tmp_path: Path) -> None:
    skill_dir = _make_skill_dir(tmp_path)
    skill = load_skill(skill_dir)
    assert "helper.sh" in skill.scripts
    assert "echo hello" in skill.scripts["helper.sh"]


def test_load_skill_files_list(tmp_path: Path) -> None:
    skill_dir = _make_skill_dir(tmp_path)
    skill = load_skill(skill_dir)
    assert "helper.sh" in skill.files
    # SKILL.md 也应在 files 中
    assert "SKILL.md" in skill.files
    # files 有序
    assert skill.files == sorted(skill.files)


def test_package_hash_stable(tmp_path: Path) -> None:
    """相同目录内容两次调用返回相同 hash。"""
    skill_dir = _make_skill_dir(tmp_path)
    h1 = package_hash(skill_dir)
    h2 = package_hash(skill_dir)
    assert h1 == h2


def test_package_hash_changes_on_content_change(tmp_path: Path) -> None:
    """修改文件内容后 hash 应改变。"""
    skill_dir = _make_skill_dir(tmp_path)
    h_before = package_hash(skill_dir)
    (skill_dir / "helper.sh").write_text(
        "#!/bin/bash\necho world\n",
        encoding="utf-8",
    )
    h_after = package_hash(skill_dir)
    assert h_before != h_after


def test_load_skill_no_skill_md(tmp_path: Path) -> None:
    """没有 SKILL.md 时 name 回退到目录名, skill_md 为空字符串。"""
    skill_dir = tmp_path / "my_skill"
    skill_dir.mkdir()
    skill = load_skill(skill_dir)
    assert skill.name == "my_skill"
    assert skill.skill_md == ""


# ── classify_roles 测试 ──────────────────────────────────────────────────────


def test_classify_roles_skill_md() -> None:
    """SKILL.md 始终归为 skill_md 角色。"""
    skill = _skill_with_files("SKILL.md")
    roles = classify_roles(skill)
    assert roles["SKILL.md"] == "skill_md"


def test_classify_roles_toplevel_script_is_entry() -> None:
    """顶层可执行脚本（无子目录）归为 entry。"""
    skill = _skill_with_files("SKILL.md", "main.py")
    roles = classify_roles(skill)
    assert roles["main.py"] == "entry"


def test_classify_roles_nested_script_is_helper() -> None:
    """子目录内的可执行脚本归为 helper。"""
    skill = _skill_with_files("SKILL.md", "utils/helper.py")
    roles = classify_roles(skill)
    assert roles["utils/helper.py"] == "helper"


def test_classify_roles_examples_dir_is_examples_tests() -> None:
    """路径含 'examples' 的脚本归为 examples_tests，不管它在哪一级。"""
    skill = _skill_with_files("SKILL.md", "examples/demo.py")
    roles = classify_roles(skill)
    assert roles["examples/demo.py"] == "examples_tests"


def test_classify_roles_test_prefix_filename_is_examples_tests() -> None:
    """文件名含 'test' 前缀（如 test_x.py）归为 examples_tests。"""
    skill = _skill_with_files("SKILL.md", "test_foo.py")
    roles = classify_roles(skill)
    assert roles["test_foo.py"] == "examples_tests"


def test_classify_roles_config_yaml() -> None:
    """配置后缀 .yaml 归为 config。"""
    skill = _skill_with_files("SKILL.md", "config.yaml")
    roles = classify_roles(skill)
    assert roles["config.yaml"] == "config"


def test_classify_roles_requirements_txt() -> None:
    """requirements*.txt 归为 config。"""
    skill = _skill_with_files("SKILL.md", "requirements.txt")
    roles = classify_roles(skill)
    assert roles["requirements.txt"] == "config"


def test_classify_roles_readme_is_helper() -> None:
    """普通文本文件（如 README.md）归为 helper（兜底）。"""
    skill = _skill_with_files("SKILL.md", "README.md")
    roles = classify_roles(skill)
    assert roles["README.md"] == "helper"


def test_classify_roles_all_files_covered() -> None:
    """classify_roles 的键集合必须与 skill.files 完全一致。"""
    relpaths = [
        "SKILL.md", "main.py", "utils/helper.py",
        "examples/demo.py", "test_foo.py",
        "config.yaml", "requirements.txt", "README.md",
    ]
    skill = _skill_with_files(*relpaths)
    roles = classify_roles(skill)
    assert set(roles.keys()) == set(skill.files)
