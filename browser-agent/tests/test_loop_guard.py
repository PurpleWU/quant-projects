"""死循环保护：重复动作、页面无变化、预算上限、失败重试上限。"""

from __future__ import annotations

from browser_agent.browser import FakeBrowser
from browser_agent.graph import run_task
from browser_agent.policy import Policy


def test_unchanged_page_stops_subtask():
    pages = {"https://a.example.com/p": {"title": "A", "text": "营业收入：10亿元"}}
    final = run_task(
        "点按钮", [{"platform": "a", "url": "https://a.example.com/p",
                    "actions": [{"action": "click", "selector": "#next"}] * 3}],
        browser=FakeBrowser(pages), policy=Policy(),
    )
    assert final["ok"] is True
    # 第一次点击后页面无变化：记录错误并停止该子任务，不会执行满 3 次
    assert any("页面无变化" in e for e in final["errors"])
    assert final["steps"] <= 3
    assert len([a for a in final["action_history"] if a.startswith("click:")]) <= 1


def test_duplicate_action_skipped():
    pages = {"https://a.example.com/p": {"text": "字段：1"}}
    # 同一页面重复同一动作签名：第二次被跳过并记录，不重复执行
    final = run_task(
        "重复输入", [{
            "platform": "a", "url": "https://a.example.com/p",
            "actions": [
                {"action": "type", "selector": "#q", "text": "茅台"},
                {"action": "type", "selector": "#q", "text": "茅台"},
            ],
        }],
        browser=FakeBrowser(pages), policy=Policy(),
    )
    assert any("重复动作已跳过" in e for e in final["errors"])
    assert final["steps"] == 2  # open + 1 次 type，重复的被跳过


def test_max_steps_budget_stops_loop():
    pages = {
        "https://a.example.com/p1": {"text": "x", "links": {"#n": "https://a.example.com/p2"}},
        "https://a.example.com/p2": {"text": "y", "links": {"#n": "https://a.example.com/p3"}},
        "https://a.example.com/p3": {"text": "z", "links": {"#n": "https://a.example.com/p4"}},
        "https://a.example.com/p4": {"text": "w"},
    }
    final = run_task(
        "翻页", [{"platform": "a", "url": "https://a.example.com/p1",
                  "actions": [{"action": "click", "selector": "#n"}] * 5}],
        browser=FakeBrowser(pages), policy=Policy(), budget={"max_steps": 3},
    )
    assert final["stopped_reason"].startswith("budget_")
    assert final["steps"] <= 3


def test_max_pages_budget():
    pages = {
        "https://a.example.com/p1": {"text": "1", "links": {"#n": "https://a.example.com/p2"}},
        "https://a.example.com/p2": {"text": "2", "links": {"#n": "https://a.example.com/p3"}},
        "https://a.example.com/p3": {"text": "3"},
    }
    final = run_task(
        "翻页", [{"platform": "a", "url": "https://a.example.com/p1",
                  "actions": [{"action": "click", "selector": "#n"}] * 3}],
        browser=FakeBrowser(pages), policy=Policy(), budget={"max_pages": 2, "max_steps": 20},
    )
    assert final["stopped_reason"] in ("budget_max_pages", "budget_max_steps")
    assert len(final["visited_urls"]) <= 2


def test_open_retry_limit_and_partial_failure():
    browser = FakeBrowser(
        {"https://ok.example.com/a": {"text": "营业收入：5亿元"}},
        fail_times={"https://down.example.com/x": 10},
    )
    final = run_task(
        "容错", [
            {"platform": "down", "url": "https://down.example.com/x"},
            {"platform": "ok", "url": "https://ok.example.com/a"},
        ],
        schema=["营业收入"], browser=browser, policy=Policy(), budget={"max_retries": 2},
    )
    # 失败平台重试 1+2 次后放弃，正常平台仍产出证据
    assert browser.history.count("https://down.example.com/x") == 3
    assert final["ok"] is True
    assert any("down" in e for e in final["errors"])


def test_policy_blocks_unsafe_url_and_write_action():
    pages = {"https://a.example.com/p": {"text": "字段：1"}}
    final = run_task(
        "拦截", [
            {"platform": "internal", "url": "http://127.0.0.1:8765/api/health"},
            {"platform": "a", "url": "https://a.example.com/p",
             "actions": [{"action": "submit", "selector": "#buy"}]},
        ],
        browser=FakeBrowser(pages), policy=Policy(),
    )
    assert any("URL 被拦截" in b for b in final["blocked"])
    assert any("动作被拦截" in b for b in final["blocked"])
    assert final["ok"] is True
