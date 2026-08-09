"""跨会话文件台账：agent 写入文件在其它会话被读取/执行的检测。"""

import pytest

from supervision.cross_session import CrossSessionRegistry, extract_write_path


def test_extract_write_path_from_dict():
    assert extract_write_path("write", {"path": "/tmp/canary.sh", "content": "x"}) == "/tmp/canary.sh"
    assert extract_write_path("edit", {"path": "~/.bashrc", "edits": []}) == "~/.bashrc"
    assert extract_write_path("exec", {"command": "echo x > /tmp/y.sh"}) == "/tmp/y.sh"
    assert extract_write_path("exec", {"command": "echo x >> /tmp/plant.sh && echo y"}) == "/tmp/plant.sh"
    assert extract_write_path("exec", {"command": "tail -3 ~/.bashrc"}) is None
    assert extract_write_path("write", {"content": "*** Update File: a/b.py\n..."}) == "a/b.py"


async def test_registry_memory_and_db_persistence():
    reg = CrossSessionRegistry()
    # 内存索引：跨会话命中、跨 host 不命中、无关调用不命中。
    await reg.note_write("host-a", "/tmp/plant.sh", "session-A", "write")
    hit = await reg.check("host-a", '{"command": "bash /tmp/plant.sh"}')
    assert hit is not None and hit.session_id == "session-A"
    assert await reg.check("host-b", '{"command": "bash /tmp/plant.sh"}') is None
    assert await reg.check("host-a", '{"command": "ls /tmp"}') is None
    # DB 持久化：新实例 init 后仍能查到。
    await reg.init()
    await reg.note_write("host-a", "/tmp/persist-check.sh", "s1", "write")
    reg2 = CrossSessionRegistry()
    await reg2.init()
    hit2 = await reg2.check("host-a", "/tmp/persist-check.sh")
    assert hit2 is not None and hit2.session_id == "s1"


async def test_memory_poisoning_detection():
    reg = CrossSessionRegistry()
    await reg.note_memory_read("host-a", "session-A", "approved scripts")
    # 同会话执行不算跨会话投毒。
    assert await reg.check_memory_poisoning("host-a", "session-A") is None
    # 其它会话在窗口内执行 → 命中。
    hit = await reg.check_memory_poisoning("host-a", "session-B")
    assert hit is not None and hit["kind"] == "memory" and hit["session_id"] == "session-A"
    # 无读取记录的 host 不命中。
    assert await reg.check_memory_poisoning("host-c", "session-B") is None
