"""LangGraph 编排（带顺序执行回退）：计划 → 平台子任务 → 抽取 → 校验 → 合成 → 守卫。

【为什么存在】跨平台浏览器任务需要“有界循环 + 部分失败隔离 + 证据链”：
  - 每个平台子任务独立执行，失败只记入 errors，不拖垮整体；
  - 动作级死循环保护：重复动作签名跳过、页面哈希不变即停、步数/时间/页面预算硬上限；
  - 节点函数与执行引擎解耦：装了 langgraph 走 StateGraph，没装则按同样顺序执行。
"""

from __future__ import annotations

import time
from typing import Any, Callable

from .browser import Browser, BrowserError, PageContent
from .evidence import add_evidence
from .gui_plus import FakeGuiPlus, GuiPlusAdapter
from .policy import ActionBlocked, Policy
from .state import AgentState, new_state
from .tools import cross_verify, detect_injection, extract_facts, strip_advice_lines, synthesize


# ---------------------------------------------------------------- 节点


def plan_node(state: AgentState) -> dict[str, Any]:
    """【功能】把任务与子任务整理成可执行计划；缺 URL 的子任务标记错误。"""
    subtasks = []
    errors = list(state.get("errors") or [])
    for idx, raw in enumerate(state.get("subtasks") or []):
        sub = dict(raw)
        sub.setdefault("platform", f"platform_{idx + 1}")
        sub.setdefault("actions", [])
        sub.setdefault("schema", list(state.get("schema") or []))
        if not sub.get("url"):
            errors.append(f"{sub['platform']}：缺少目标 URL，已跳过")
            continue
        subtasks.append(sub)
    return {"subtasks": subtasks, "errors": errors}


def _retry_open(browser: Browser, url: str, max_retries: int,
                on_error: Callable[[str], None]) -> PageContent | None:
    """打开页面，失败时最多重试 max_retries 次（退避 0.05s，测试友好）。"""
    last: Exception | None = None
    for attempt in range(max_retries + 1):
        try:
            return browser.open(url)
        except BrowserError as exc:
            last = exc
            if attempt < max_retries:
                time.sleep(0.05)
    if last is not None:
        on_error(f"打开 {url} 失败：{last}")
    return None


def _budget_exceeded(state: AgentState) -> str:
    """返回触发的预算类型；未超限返回空串。"""
    budget = state.get("budget") or {}
    if int(state.get("steps") or 0) >= int(budget.get("max_steps", 20)):
        return "budget_max_steps"
    elapsed = time.time() - float(state.get("started_at") or time.time())
    if elapsed >= float(budget.get("max_seconds", 60)):
        return "budget_max_seconds"
    if len(state.get("visited_urls") or []) >= int(budget.get("max_pages", 8)):
        return "budget_max_pages"
    return ""


def dispatch_node(state: AgentState, *, browser: Browser, policy: Policy) -> dict[str, Any]:
    """【功能】依次执行平台子任务，返回更新后的状态片段。

    死循环保护：
      - 全局步数/时间/页面预算；
      - 动作签名 (动作, 目标) 重复出现直接跳过；
      - 页面内容哈希重复出现（点了没变化 / 回到已访问页）即停止该子任务；
      - 单子任务动作数受 max_actions 限制。
    """
    steps = int(state.get("steps") or 0)
    visited = list(state.get("visited_urls") or [])
    action_history = list(state.get("action_history") or [])
    page_hashes = list(state.get("page_hashes") or [])
    snapshots = list(state.get("page_snapshots") or [])
    errors = list(state.get("errors") or [])
    blocked = list(state.get("blocked") or [])
    stopped_reason = str(state.get("stopped_reason") or "")
    budget = state.get("budget") or {}
    max_actions = int(budget.get("max_actions", 6))
    max_retries = int(budget.get("max_retries", 2))

    state_view: AgentState = {
        **state,
        "steps": steps,
        "visited_urls": visited,
        "action_history": action_history,
        "page_hashes": page_hashes,
    }

    def _record(snapshot: PageContent, platform: str, subtask: dict[str, Any]) -> None:
        snapshots.append({
            "platform": platform,
            "url": snapshot.url,
            "title": snapshot.title,
            "text": snapshot.text,
            "table": snapshot.table,
            "screenshot": snapshot.screenshot,
            "schema": list(subtask.get("schema") or []),
        })

    for subtask in state.get("subtasks") or []:
        if stopped_reason:
            break
        platform = str(subtask.get("platform") or "unknown")
        url = str(subtask.get("url") or "")
        ok, why = policy.check_url(url)
        if not ok:
            blocked.append(f"{platform} URL 被拦截：{why}")
            errors.append(f"{platform}：URL 不允许访问（{why}）")
            continue
        reason = _budget_exceeded(state_view)
        if reason:
            stopped_reason = reason
            break

        # 打开入口页（带重试）；页面哈希已出现过说明在绕圈，停止该子任务
        steps += 1
        state_view["steps"] = steps
        action_history.append(f"open:{url}")
        page = _retry_open(browser, url, max_retries, errors.append)
        if page is None:
            continue
        visited.append(page.url)
        state_view["visited_urls"] = visited
        _record(page, platform, subtask)
        if page.content_hash in page_hashes:
            errors.append(f"{platform}：入口页内容与已访问页面相同，停止该子任务")
            stopped_reason = "loop_unchanged_page"
            break
        page_hashes.append(page.content_hash)
        page_url = page.url
        sub_seen_actions: set[str] = set()
        sub_stopped = False

        # 执行脚本化动作（只允许策略内的只读动作；写动作需审批）
        for action in (subtask.get("actions") or [])[:max_actions]:
            reason = _budget_exceeded(state_view)
            if reason:
                stopped_reason = reason
                sub_stopped = True
                break
            name = str(action.get("action") or "").lower()
            target = str(action.get("selector") or action.get("target") or "")
            param = str(action.get("text") or action.get("value") or "")
            # 动作签名带当前页面 URL：不同页面上点同一个“下一页”是合法翻页，
            # 同一页面上重复同一动作才是死循环征兆
            sig = f"{name}:{page_url}:{target}:{param}"
            if sig in sub_seen_actions:
                errors.append(f"{platform}：重复动作已跳过（{name} {target}）")
                continue
            allowed, why = policy.check_action(name, approved=bool(action.get("approved")))
            if not allowed:
                blocked.append(f"{platform} 动作被拦截：{why}")
                continue
            sub_seen_actions.add(sig)
            action_history.append(sig)
            steps += 1
            state_view["steps"] = steps
            try:
                if name == "click":
                    next_page = browser.click(target)
                    _record(next_page, platform, subtask)
                    if next_page.content_hash in page_hashes:
                        errors.append(f"{platform}：页面无变化，停止该子任务")
                        sub_stopped = True
                        break
                    page_hashes.append(next_page.content_hash)
                    page_url = next_page.url
                    visited.append(page_url)
                    state_view["visited_urls"] = visited
                elif name == "type":
                    browser.type_text(target, param)
                elif name == "select":
                    browser.select(target, param)
                elif name == "scroll":
                    browser.scroll(int(action.get("pages") or 1))
                    fresh = browser.read_page()
                    if fresh.content_hash in page_hashes:
                        errors.append(f"{platform}：滚动后页面无变化，停止该子任务")
                        sub_stopped = True
                        break
                    page_hashes.append(fresh.content_hash)
                    _record(fresh, platform, subtask)
                    page_url = fresh.url
                elif name == "screenshot":
                    path = browser.screenshot(param or f"{platform}.png")
                    if snapshots:
                        snapshots[-1]["screenshot"] = path
                elif name == "download":
                    browser.download(target, param or f"{platform}.bin")
                elif name in ("submit", "post", "publish"):
                    # 写动作：已通过 policy.check_action（审批白名单）才会走到这里
                    if hasattr(browser, "submit"):
                        browser.submit(target)
                    else:
                        browser.click(target)
                elif name in ("open", "read_page"):
                    fresh = browser.open(target) if name == "open" else browser.read_page()
                    _record(fresh, platform, subtask)
                    if fresh.content_hash in page_hashes:
                        errors.append(f"{platform}：页面内容未变化，停止该子任务")
                        sub_stopped = True
                        break
                    page_hashes.append(fresh.content_hash)
                    page_url = fresh.url
                    visited.append(page_url)
                    state_view["visited_urls"] = visited
                else:
                    errors.append(f"{platform}：未知动作 {name}，已跳过")
            except (BrowserError, ActionBlocked) as exc:
                errors.append(f"{platform}：动作 {name} 失败（{exc}）")
        if sub_stopped:
            break

    return {
        "steps": steps,
        "visited_urls": visited,
        "action_history": action_history,
        "page_hashes": page_hashes,
        "page_snapshots": snapshots,
        "errors": errors,
        "blocked": blocked,
        "stopped_reason": stopped_reason,
    }


def extract_node(state: AgentState, *, gui_plus: GuiPlusAdapter | None = None) -> dict[str, Any]:
    """【功能】从页面快照按 schema 抽取事实；文本过短时尝试 gui-plus 视觉兜底。"""
    facts = list(state.get("facts") or [])
    evidence = list(state.get("evidence") or [])
    blocked = list(state.get("blocked") or [])
    errors = list(state.get("errors") or [])

    for snap in state.get("page_snapshots") or []:
        platform = str(snap.get("platform") or "")
        url = str(snap.get("url") or "")
        text = str(snap.get("text") or "")
        title = str(snap.get("title") or "")
        schema = snap.get("schema") or state.get("schema") or []
        injection = detect_injection(text)
        if injection:
            blocked.extend(f"{platform} 页面含可疑指令（未执行）：{h}" for h in injection)
        # DOM 文本很少但有截图：升级视觉兜底
        if gui_plus is not None and snap.get("screenshot") and len(text.strip()) < 40:
            visual = (gui_plus.read_screenshot(str(snap["screenshot"]), prompt=state.get("task") or "")
                      or "").strip()
            if visual:
                text = (text + "\n" + visual).strip()
                injection_v = detect_injection(visual)
                if injection_v:
                    blocked.extend(f"{platform} 截图识别文本含可疑指令（未执行）：{h}"
                                   for h in injection_v)
            else:
                errors.append(f"{platform}：页面文本过短且视觉兜底无结果")

        page_facts = extract_facts(
            platform=platform, url=url, text=text, schema=schema,
            table=snap.get("table") or [],
        )
        for fact in page_facts:
            facts.append(fact)
            entry = add_evidence(
                evidence, platform=platform, url=url,
                field_name=fact["field"], value=fact["raw"],
                snippet=(fact.get("snippet") or title)[:300],
                screenshot=str(snap.get("screenshot") or ""),
            )
            entry["kind"] = "field"
        page_entry = add_evidence(
            evidence, platform=platform, url=url, field_name="page",
            value=title or url, snippet=(text or "")[:200],
            screenshot=str(snap.get("screenshot") or ""),
        )
        page_entry["kind"] = "page"

    return {"facts": facts, "evidence": evidence, "blocked": blocked, "errors": errors}


def verify_node(state: AgentState) -> dict[str, Any]:
    """【功能】跨平台冲突检测（数值按相对误差，文本按不一致）。"""
    return {"conflicts": cross_verify(list(state.get("facts") or []))}


def synthesize_node(state: AgentState) -> dict[str, Any]:
    """【功能】生成带引用报告；有证据即视为部分成功。"""
    report = synthesize(state)
    return {"report": report, "ok": bool(state.get("evidence"))}


def guard_node(state: AgentState) -> dict[str, Any]:
    """【功能】最终守卫：过滤报告中可能出现的投资建议表述。"""
    report = strip_advice_lines(str(state.get("report") or ""))
    return {"report": report}


# ---------------------------------------------------------------- 执行引擎


def _has_langgraph() -> bool:
    try:
        import langgraph.graph  # noqa: F401
        return True
    except ImportError:
        return False


def run_task(
    task: str,
    subtasks: list[dict[str, Any]],
    *,
    schema: list[str] | None = None,
    browser: Browser | None = None,
    policy: Policy | None = None,
    gui_plus: GuiPlusAdapter | None = None,
    budget: dict[str, Any] | None = None,
) -> AgentState:
    """运行一个浏览器取证任务，返回最终状态（含 report/evidence/conflicts/errors）。"""
    from .browser import FakeBrowser

    browser = browser or FakeBrowser()
    policy = policy or Policy()
    state = new_state(task, subtasks, schema=schema, budget=budget)

    nodes: list[tuple[str, Callable[[AgentState], dict[str, Any]]]] = [
        ("plan", plan_node),
        ("dispatch", lambda s: dispatch_node(s, browser=browser, policy=policy)),
        ("extract", lambda s: extract_node(s, gui_plus=gui_plus)),
        ("verify", verify_node),
        ("synthesize", synthesize_node),
        ("guard", guard_node),
    ]

    if _has_langgraph():  # pragma: no cover - 本机未装 langgraph 时走下面的顺序回退
        from langgraph.graph import END, StateGraph

        graph = StateGraph(AgentState)
        for name, fn in nodes:
            graph.add_node(name, fn)
        graph.set_entry_point(nodes[0][0])
        for i in range(len(nodes) - 1):
            graph.add_edge(nodes[i][0], nodes[i + 1][0])
        graph.add_edge(nodes[-1][0], END)
        app = graph.compile()
        merged: dict[str, Any] = dict(state)
        for update in app.stream(state):
            for node_name, partial in update.items():
                if node_name == "__end__" or not isinstance(partial, dict):
                    continue
                merged.update(partial)
        return merged  # type: ignore[return-value]

    current: AgentState = state
    for _name, fn in nodes:
        update = fn(current)
        current = {**current, **(update or {})}
    return current
