"""HTTP 任务入口与写操作审批流测试（离线，不启动真实浏览器）。"""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request

import pytest

from browser_agent.browser import FakeBrowser
from browser_agent.graph import run_task
from browser_agent.mcp_server import TaskManager, call_tool
from browser_agent.policy import Policy
from browser_agent.service import make_server

PAGES = {
    "https://notice.example.com/a": {"title": "A", "text": "营业收入：10亿元"},
}


def _manager(background: bool = False):
    return TaskManager(
        browser_factory=lambda: FakeBrowser(PAGES),
        policy=Policy(allowed_domains=("notice.example.com",)),
        background=background,
    )


def _req(url: str, *, method: str = "GET", body: dict | None = None, token: str = ""):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Internal-Token"] = token
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


@pytest.fixture()
def server():
    mgr = _manager()
    srv = make_server(mgr, host="127.0.0.1", port=0, token="secret-token")
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        yield base, mgr
    finally:
        srv.shutdown()
        srv.server_close()


def test_http_health_and_auth(server):
    base, _ = server
    code, data = _req(base + "/health")
    assert code == 200 and data["ok"] is True
    assert "browser_task_submit" in data["tools"]

    code, data = _req(base + "/tasks", method="POST", body={"task": "x", "subtasks": []})
    assert code == 401 and data["ok"] is False
    code, data = _req(base + "/nope", token="secret-token")
    assert code == 404


def test_http_submit_and_poll_result(server):
    base, _ = server
    code, data = _req(base + "/tasks", method="POST", token="secret-token", body={
        "task": "读取营业收入",
        "subtasks": [{"platform": "notice", "url": "https://notice.example.com/a"}],
        "schema": ["营业收入"],
    })
    assert code == 200 and data["ok"] is True
    tid = data["task_id"]

    code, got = _req(f"{base}/tasks/{tid}", token="secret-token")
    assert code == 200 and got["status"] == "done"
    assert got["result"]["ok"] is True
    assert "营业收入" in got["result"]["report"]
    assert got["result"]["approvals"] == []

    code, missing = _req(f"{base}/tasks/task_missing", token="secret-token")
    assert code == 404


def test_http_rejects_bad_body_and_unknown_task(server):
    base, _ = server
    # 非 JSON 请求体
    req = urllib.request.Request(base + "/tasks", data=b"not-json",
                                 headers={"X-Internal-Token": "secret-token",
                                          "Content-Type": "application/json"}, method="POST")
    try:
        urllib.request.urlopen(req, timeout=5)
        raise AssertionError("应返回 400")
    except urllib.error.HTTPError as exc:
        assert exc.code == 400

    code, data = _req(base + "/tasks", method="POST", token="secret-token",
                      body={"task": "x", "subtasks": [{"platform": "p", "url": "https://notice.example.com/a"}],
                            "mode": "interactive"})
    assert code == 400 and data["ok"] is False


def test_approved_write_action_executes_only_with_whitelist():
    pages = {"https://notice.example.com/form": {"title": "表单", "text": "营业收入：10亿元"}}
    sub = {
        "platform": "notice", "url": "https://notice.example.com/form",
        "actions": [{"action": "submit", "selector": "#confirm"}],
    }
    # 未审批：submit 被拦截
    browser = FakeBrowser(pages)
    final = run_task("提交", [sub], browser=browser, policy=Policy())
    assert any("动作被拦截" in b for b in final["blocked"])
    assert ("submit", "#confirm") not in browser.actions

    # 审批白名单：允许执行 submit
    browser2 = FakeBrowser(pages)
    final2 = run_task("提交", [sub], browser=browser2, policy=Policy().with_approvals(["submit"]))
    assert ("submit", "#confirm") in browser2.actions
    assert not any("动作被拦截" in b for b in final2["blocked"])


def test_manager_from_env_uses_policy_and_fake_browser(monkeypatch):
    from browser_agent.service import manager_from_env

    monkeypatch.setenv("BROWSER_AGENT_BROWSER", "fake")
    monkeypatch.setenv("BROWSER_ALLOWED_DOMAINS", "example.com, notice.example.com")
    monkeypatch.delenv("GUI_PLUS_ENDPOINT", raising=False)
    mgr = manager_from_env(background=False)
    assert mgr._background is False
    assert mgr._policy.allowed_domains == ("example.com", "notice.example.com")
    out = call_tool(mgr, "browser_task_submit", {
        "task": "x", "subtasks": [{"platform": "p", "url": "https://evil.org/a"}],
    })["structuredContent"]
    res = call_tool(mgr, "browser_task_result", {"task_id": out["task_id"]})["structuredContent"]
    assert any("URL 被拦截" in b for b in res["result"]["blocked"])


def test_task_manager_approval_mode_requires_explicit_actions():
    mgr = _manager()
    bad = call_tool(mgr, "browser_task_submit", {
        "task": "x", "subtasks": [{"platform": "p", "url": "https://notice.example.com/a"}],
        "mode": "approved",
    })["structuredContent"]
    assert bad["ok"] is False and "approved_actions" in bad["error"]

    ok = call_tool(mgr, "browser_task_submit", {
        "task": "提交", "subtasks": [{
            "platform": "notice", "url": "https://notice.example.com/a",
            "actions": [{"action": "submit", "selector": "#go"}],
        }],
        "mode": "approved", "approved_actions": ["submit"],
    })["structuredContent"]
    assert ok["ok"] is True
    res = call_tool(mgr, "browser_task_result", {"task_id": ok["task_id"]})["structuredContent"]
    assert res["result"]["approvals"] == ["submit"]
    assert not any("动作被拦截" in b for b in res["result"]["blocked"])
