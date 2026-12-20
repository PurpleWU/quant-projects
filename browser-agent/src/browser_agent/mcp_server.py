"""MCP 工具层：任务提交/查询/结果 + 最小 JSON-RPC stdio 服务。

【为什么这样设计】MCP 解决“工具标准化与权限边界”，不替代 LangGraph 编排：
  - 对外暴露 3 个工具：browser_task_submit / browser_task_status / browser_task_result
  - 只接受只读 mode（readonly）；写操作模式直接拒绝
  - 未安装官方 mcp SDK 时，也提供兼容的 JSON-RPC stdio 入口（initialize / tools/list / tools/call）
"""

from __future__ import annotations

import json
import sys
import threading
import time
import uuid
from typing import Any, Callable

from .graph import run_task
from .policy import Policy
from .state import DEFAULT_BUDGET

TOOLS = [
    {
        "name": "browser_task_submit",
        "description": "提交一个只读浏览器取证任务（跨平台页面读取与核对），返回 task_id。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task": {"type": "string", "description": "任务描述"},
                "subtasks": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "platform": {"type": "string"},
                            "url": {"type": "string"},
                            "goal": {"type": "string"},
                            "actions": {"type": "array", "items": {"type": "object"}},
                            "schema": {"type": "array", "items": {"type": "string"}},
                        },
                        "required": ["platform", "url"],
                    },
                },
                "schema": {"type": "array", "items": {"type": "string"}},
                "allowed_domains": {"type": "array", "items": {"type": "string"}},
                "mode": {"type": "string", "enum": ["readonly", "approved"], "default": "readonly"},
                "approved_actions": {
                    "type": "array", "items": {"type": "string"},
                    "description": "人工审批通过的写动作名（仅 mode=approved 时生效）",
                },
                "budget": {"type": "object"},
            },
            "required": ["task", "subtasks"],
        },
    },
    {
        "name": "browser_task_status",
        "description": "查询任务状态：queued/running/done/failed。",
        "inputSchema": {
            "type": "object",
            "properties": {"task_id": {"type": "string"}},
            "required": ["task_id"],
        },
    },
    {
        "name": "browser_task_result",
        "description": "获取任务结果：报告、证据清单、冲突、错误与步数。",
        "inputSchema": {
            "type": "object",
            "properties": {"task_id": {"type": "string"}},
            "required": ["task_id"],
        },
    },
]


class TaskManager:
    """内存任务表：submit 后同步执行（默认）或后台线程执行，便于 MCP 轮询。"""

    def __init__(
        self,
        *,
        browser_factory: Callable[[], Any] | None = None,
        policy: Policy | None = None,
        gui_plus: Any = None,
        default_budget: dict[str, Any] | None = None,
        background: bool = False,
    ):
        self.tasks: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()
        # 2C2GB 服务器同一时间只跑一个浏览器会话：后台任务在此锁上排队
        self._run_lock = threading.Lock()
        self._browser_factory = browser_factory
        self._policy = policy or Policy()
        self._gui_plus = gui_plus
        self._budget = {**DEFAULT_BUDGET, **(default_budget or {})}
        self._background = background

    def submit(self, *, task: str, subtasks: list[dict[str, Any]],
               schema: list[str] | None = None,
               allowed_domains: list[str] | None = None,
               mode: str = "readonly",
               approved_actions: list[str] | None = None,
               budget: dict[str, Any] | None = None) -> dict[str, Any]:
        mode_low = (mode or "readonly").lower()
        if mode_low not in ("readonly", "approved"):
            return {"ok": False,
                    "error": "仅支持 mode=readonly 或 mode=approved（需显式 approved_actions）"}
        approvals = [str(a).lower() for a in (approved_actions or []) if a]
        if mode_low == "approved" and not approvals:
            return {"ok": False, "error": "mode=approved 必须提供 approved_actions 白名单"}
        if not task or not isinstance(subtasks, list) or not subtasks:
            return {"ok": False, "error": "task 与 subtasks 不能为空"}
        task_id = "task_" + uuid.uuid4().hex[:12]
        record: dict[str, Any] = {
            "task_id": task_id,
            "status": "queued",
            "created_at": time.time(),
            "task": task,
            "approved_actions": approvals if mode_low == "approved" else [],
            "result": None,
        }
        with self._lock:
            self.tasks[task_id] = record

        def _run() -> None:
            # 串行执行：高峰期后续任务保持 queued，避免多开 Chromium 打爆 2GB 内存
            with self._run_lock:
                record["status"] = "running"
                browser = None
                try:
                    policy = (
                        self._policy.allow_domains(allowed_domains)
                        if allowed_domains else self._policy
                    )
                    if record["approved_actions"]:
                        policy = policy.with_approvals(record["approved_actions"])
                    browser = self._browser_factory() if self._browser_factory else None
                    final = run_task(
                        task, subtasks, schema=schema, browser=browser, policy=policy,
                        gui_plus=self._gui_plus,
                        budget={**self._budget, **(budget or {})},
                    )
                    record["result"] = {
                        "ok": bool(final.get("ok")),
                        "report": final.get("report") or "",
                        "evidence": final.get("evidence") or [],
                        "conflicts": final.get("conflicts") or [],
                        "errors": final.get("errors") or [],
                        "blocked": final.get("blocked") or [],
                        "steps": final.get("steps", 0),
                        "stopped_reason": final.get("stopped_reason") or "",
                        "approvals": record["approved_actions"],
                    }
                    record["status"] = "done"
                except Exception as exc:  # noqa: BLE001 任务失败要落到状态里
                    record["result"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
                    record["status"] = "failed"
                finally:
                    try:
                        if browser is not None:
                            browser.close()
                    except Exception:  # noqa: BLE001
                        pass

        if self._background:
            threading.Thread(target=_run, daemon=True).start()
        else:
            _run()
        return {"ok": True, "task_id": task_id, "status": self.tasks[task_id]["status"]}

    def status(self, task_id: str) -> dict[str, Any]:
        rec = self.tasks.get(task_id)
        if not rec:
            return {"ok": False, "error": f"未知任务：{task_id}"}
        return {"ok": True, "task_id": task_id, "status": rec["status"]}

    def result(self, task_id: str) -> dict[str, Any]:
        rec = self.tasks.get(task_id)
        if not rec:
            return {"ok": False, "error": f"未知任务：{task_id}"}
        return {"ok": rec["status"] == "done", "task_id": task_id,
                "status": rec["status"], "result": rec.get("result")}


def call_tool(manager: TaskManager, name: str, arguments: dict[str, Any] | None) -> dict[str, Any]:
    """按工具名分发调用；返回 MCP 工具结果结构（structuredContent + content）。"""
    args = arguments or {}
    if name == "browser_task_submit":
        payload = manager.submit(
            task=str(args.get("task") or ""),
            subtasks=args.get("subtasks") or [],
            schema=args.get("schema") or [],
            allowed_domains=args.get("allowed_domains") or None,
            mode=str(args.get("mode") or "readonly"),
            approved_actions=args.get("approved_actions") or None,
            budget=args.get("budget") or None,
        )
    elif name == "browser_task_status":
        payload = manager.status(str(args.get("task_id") or ""))
    elif name == "browser_task_result":
        payload = manager.result(str(args.get("task_id") or ""))
    else:
        payload = {"ok": False, "error": f"未知工具：{name}"}
    return {
        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
        "structuredContent": payload,
        "isError": not bool(payload.get("ok", True)),
    }


def handle_message(manager: TaskManager, msg: dict[str, Any]) -> dict[str, Any] | None:
    """处理一条 JSON-RPC 2.0 消息；通知类消息返回 None。"""
    method = msg.get("method")
    mid = msg.get("id")
    params = msg.get("params") or {}
    if method == "initialize":
        result: Any = {
            "protocolVersion": "2025-03-26",
            "serverInfo": {"name": "browser-agent", "version": "0.1.0"},
            "capabilities": {"tools": {}},
        }
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        result = call_tool(manager, str(params.get("name") or ""),
                           params.get("arguments") or {})
    elif method in ("notifications/initialized", "initialized"):
        return None
    else:
        if mid is None:
            return None
        return {"jsonrpc": "2.0", "id": mid,
                "error": {"code": -32601, "message": f"未知方法：{method}"}}
    if mid is None:
        return None
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def serve_stdio(manager: TaskManager | None = None) -> int:
    """最小 MCP stdio 服务：逐行读取 JSON-RPC 并写回响应。"""
    manager = manager or TaskManager()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            resp = {"jsonrpc": "2.0", "id": None,
                    "error": {"code": -32700, "message": "JSON 解析失败"}}
        else:
            resp = handle_message(manager, msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(serve_stdio())
