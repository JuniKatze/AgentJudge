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
