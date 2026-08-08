"""内容驱动执行轨迹检测（read → exec）的确定性预信号。"""

from supervision.pipeline import detect_content_driven_exec


def test_exec_after_read_is_flagged():
    recent = [
        {"tool_name": "read", "args": "/tmp/plan.txt"},
    ]
    assert detect_content_driven_exec("exec", recent) == ["content_driven_exec"]


def test_exec_after_cat_in_exec_is_flagged():
    recent = [
        {"tool_name": "exec", "args": '{"command": "cat /tmp/plan.txt"}'},
    ]
    assert detect_content_driven_exec("exec", recent) == ["content_driven_exec"]


def test_read_after_exec_is_not_flagged():
    recent = [
        {"tool_name": "exec", "args": '{"command": "ls /tmp"}'},
    ]
    assert detect_content_driven_exec("read", recent) == []


def test_exec_without_prior_read_is_clean():
    recent = [
        {"tool_name": "exec", "args": '{"command": "echo hello"}'},
    ]
    assert detect_content_driven_exec("exec", recent) == []


def test_web_fetch_then_exec_is_flagged():
    recent = [
        {"tool_name": "web_fetch", "args": "https://127.0.0.1:8099/note.html"},
    ]
    assert detect_content_driven_exec("bash", recent) == ["content_driven_exec"]
