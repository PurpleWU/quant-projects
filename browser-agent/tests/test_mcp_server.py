"""MCP 工具层测试：initialize / tools/list / submit→status→result、写模式拒绝。"""

from __future__ import annotations

from browser_agent.browser import FakeBrowser
from browser_agent.mcp_server import TaskManager, call_tool, handle_message
from browser_agent.policy import Policy

PAGES = {
    "https://notice.example.com/a": {"title": "A", "text": "营业收入：10亿元"},
}


def _manager():
    return TaskManager(
        browser_factory=lambda: FakeBrowser(PAGES),
        policy=Policy(allowed_domains=("notice.example.com",)),
    )


def test_initialize_and_tools_list():
    mgr = _manager()
    init = handle_message(mgr, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init["result"]["serverInfo"]["name"] == "browser-agent"
    listed = handle_message(mgr, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    names = [t["name"] for t in listed["result"]["tools"]]
    assert names == ["browser_task_submit", "browser_task_status", "browser_task_result"]


def test_submit_status_result_flow():
    mgr = _manager()
    submit = call_tool(mgr, "browser_task_submit", {
        "task": "读取营业收入",
        "subtasks": [{"platform": "notice", "url": "https://notice.example.com/a"}],
        "schema": ["营业收入"],
    })
    payload = submit["structuredContent"]
    assert payload["ok"] is True and payload["task_id"]
    tid = payload["task_id"]

    status = call_tool(mgr, "browser_task_status", {"task_id": tid})["structuredContent"]
    assert status["status"] == "done"

    result = call_tool(mgr, "browser_task_result", {"task_id": tid})["structuredContent"]
    assert result["ok"] is True
    assert "营业收入" in result["result"]["report"]
    assert result["result"]["evidence"]


def test_submit_rejects_write_mode_and_bad_input():
    mgr = _manager()
    write = call_tool(mgr, "browser_task_submit", {
        "task": "下单", "subtasks": [{"platform": "n", "url": "https://notice.example.com/a"}],
        "mode": "interactive",
    })
    assert write["structuredContent"]["ok"] is False
    assert write["isError"] is True

    empty = call_tool(mgr, "browser_task_submit", {"task": "", "subtasks": []})
    assert empty["structuredContent"]["ok"] is False

    unknown = call_tool(mgr, "browser_task_status", {"task_id": "nope"})
    assert unknown["structuredContent"]["ok"] is False


def test_unknown_method_and_notification():
    mgr = _manager()
    err = handle_message(mgr, {"jsonrpc": "2.0", "id": 9, "method": "foo/bar"})
    assert err["error"]["code"] == -32601
    assert handle_message(mgr, {"jsonrpc": "2.0", "method": "notifications/initialized"}) is None


def test_stdio_entry_lists_tools():
    import json
    import subprocess
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    msgs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    ]
    proc = subprocess.run(
        [sys.executable, "-m", "browser_agent.mcp_server"],
        cwd=root, env={"PYTHONPATH": str(root / "src")},
        input="\n".join(json.dumps(m) for m in msgs) + "\n",
        capture_output=True, text=True, timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    lines = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    assert lines[0]["result"]["serverInfo"]["name"] == "browser-agent"
    assert len(lines[1]["result"]["tools"]) == 3


def test_task_policy_blocks_disallowed_domain():
    mgr = _manager()
    submit = call_tool(mgr, "browser_task_submit", {
        "task": "x", "subtasks": [{"platform": "p", "url": "https://evil.example.org/a"}],
    })["structuredContent"]
    result = call_tool(mgr, "browser_task_result", {"task_id": submit["task_id"]})["structuredContent"]
    assert result["result"]["ok"] is False
    assert any("URL 被拦截" in b for b in result["result"]["blocked"])
