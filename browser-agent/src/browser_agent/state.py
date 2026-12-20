"""智能体状态结构与默认预算。

【为什么用普通 dict 作为状态】LangGraph 的 StateGraph 与轻量顺序回退共用同一份
  状态字典，避免两套执行引擎的结构漂移；字段语义在 AgentStateNotes 里说明。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, TypedDict


class AgentState(TypedDict, total=False):
    """编排状态（total=False，节点只返回自己更新的字段）。

    task: 用户任务描述
    subtasks: 平台子任务列表 [{platform, url, goal, schema, actions}]
    schema: 统一抽取字段名列表
    budget: 预算 dict（max_steps/max_seconds/max_pages/max_retries/max_actions）
    started_at: 起始时间戳（time.time()）
    steps: 已执行的动作/页面步数
    visited_urls: 已访问 URL
    action_history: 动作签名历史（用于死循环检测）
    page_hashes: 访问过的页面内容哈希
    evidence: 证据账本条目
    facts: 抽取到的结构化事实
    conflicts: 跨平台冲突列表
    errors: 平台级错误（部分失败不拖垮整体）
    blocked: 被拦截的提示词注入/危险动作记录
    stopped_reason: 提前停止原因（budget_* / loop_*）
    report: 最终报告 markdown
    ok: 是否成功产出报告
    """

    task: str
    subtasks: list[dict[str, Any]]
    schema: list[str]
    budget: dict[str, Any]
    started_at: float
    steps: int
    visited_urls: list[str]
    action_history: list[str]
    page_hashes: list[str]
    evidence: list[dict[str, Any]]
    page_snapshots: list[dict[str, Any]]
    facts: list[dict[str, Any]]
    conflicts: list[dict[str, Any]]
    errors: list[str]
    blocked: list[str]
    stopped_reason: str
    report: str
    ok: bool


DEFAULT_BUDGET: dict[str, Any] = {
    "max_steps": 20,       # 全局动作/步数上限
    "max_seconds": 60.0,   # 全局墙钟超时
    "max_pages": 8,        # 访问页面总数上限
    "max_retries": 2,      # 单个动作失败重试上限
    "max_actions": 6,      # 单个平台子任务内的感知-行动循环上限
}


def new_state(
    task: str,
    subtasks: list[dict[str, Any]],
    schema: list[str] | None = None,
    budget: dict[str, Any] | None = None,
) -> AgentState:
    """构造初始状态。预算字段可局部覆盖默认值。"""
    merged = {**DEFAULT_BUDGET, **(budget or {})}
    return {
        "task": task,
        "subtasks": subtasks,
        "schema": list(schema or []),
        "budget": merged,
        "started_at": datetime.now(timezone.utc).timestamp(),
        "steps": 0,
        "visited_urls": [],
        "action_history": [],
        "page_hashes": [],
        "evidence": [],
        "page_snapshots": [],
        "facts": [],
        "conflicts": [],
        "errors": [],
        "blocked": [],
        "stopped_reason": "",
        "report": "",
        "ok": False,
    }
