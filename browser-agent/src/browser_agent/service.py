"""浏览器智能体的 HTTP 任务入口（标准库实现，零额外依赖）。

【为什么存在】MCP stdio 适合被单个 Agent 进程拉起；qframe/前端调度需要 HTTP +
  轮询任务状态。这里提供最小 REST 接口，默认只监听 127.0.0.1 并支持内部 token。
【接口】
  GET  /health                → {ok, version, tools}
  POST /tasks                 → 提交任务（readonly / approved），返回 task_id
  GET  /tasks/<task_id>       → {ok, task_id, status, result}
【认证】环境变量 BROWSER_AGENT_TOKEN 或构造参数 token 非空时，要求请求头
  X-Internal-Token 一致；不配置 token 仅建议在本机回环地址使用。
【使用方法】
  python -m browser_agent.service --host 127.0.0.1 --port 8780
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from .mcp_server import TOOLS, TaskManager, call_tool

_TASK_RE = re.compile(r"^/tasks/([A-Za-z0-9_\-]+)$")


def _make_handler(manager: TaskManager, token: str):
    class Handler(BaseHTTPRequestHandler):
        server_version = "browser-agent/0.1"

        def log_message(self, fmt: str, *args: Any) -> None:  # 静默访问日志，避免污染 stdout
            return

        def _send(self, code: int, payload: dict) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _authorized(self) -> bool:
            if not token:
                return True
            got = (self.headers.get("X-Internal-Token") or "").strip()
            return got == token

        def _read_json(self) -> dict | None:
            try:
                length = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                return None
            if length <= 0 or length > 2 * 1024 * 1024:
                return None
            raw = self.rfile.read(length)
            try:
                data = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                return None
            return data if isinstance(data, dict) else None

        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/health":
                self._send(200, {
                    "ok": True, "version": "0.1.0",
                    "tools": [t["name"] for t in TOOLS],
                })
                return
            if not self._authorized():
                self._send(401, {"ok": False, "error": "未授权"})
                return
            m = _TASK_RE.match(self.path)
            if m:
                task_id = m.group(1)
                status = manager.status(task_id)
                if not status.get("ok"):
                    self._send(404, status)
                    return
                res = manager.result(task_id)
                self._send(200, {
                    "ok": True, "task_id": task_id, "status": status["status"],
                    "result": res.get("result"),
                })
                return
            self._send(404, {"ok": False, "error": "未知路径"})

        def do_POST(self) -> None:  # noqa: N802
            if not self._authorized():
                self._send(401, {"ok": False, "error": "未授权"})
                return
            if self.path != "/tasks":
                self._send(404, {"ok": False, "error": "未知路径"})
                return
            body = self._read_json()
            if body is None:
                self._send(400, {"ok": False, "error": "请求体必须是 JSON 对象"})
                return
            out = call_tool(manager, "browser_task_submit", body)["structuredContent"]
            self._send(200 if out.get("ok") else 400, out)

    return Handler


def make_server(
    manager: TaskManager | None = None,
    *,
    host: str = "127.0.0.1",
    port: int = 8780,
    token: str = "",
) -> ThreadingHTTPServer:
    """创建 HTTP 服务（port=0 可随机端口，测试用），调用方负责 serve_forever/shutdown。"""
    manager = manager or TaskManager()
    server = ThreadingHTTPServer((host, int(port)), _make_handler(manager, token))
    server.manager = manager  # type: ignore[attr-defined]
    server.daemon_threads = True
    return server


def manager_from_env(*, background: bool = True) -> TaskManager:
    """按环境变量组装生产 TaskManager：真实 Playwright 浏览器 + 策略 + 可选视觉兜底。

    环境变量：
      BROWSER_AGENT_BROWSER=playwright|fake（默认 playwright）
      BROWSER_ALLOWED_DOMAINS=逗号分隔域名白名单（空=允许公网但拦截内网）
      BROWSER_TIMEOUT_MS=单页超时（默认 15000）
      GUI_PLUS_ENDPOINT / GUI_PLUS_TOKEN（可选视觉兜底）
    """
    from .browser import FakeBrowser, PlaywrightBrowser
    from .gui_plus import HttpGuiPlus
    from .policy import Policy

    domains = [d.strip() for d in os.getenv("BROWSER_ALLOWED_DOMAINS", "").split(",") if d.strip()]
    policy = Policy(allowed_domains=domains, resolve_dns=True)
    kind = os.getenv("BROWSER_AGENT_BROWSER", "playwright").strip().lower()
    if kind == "fake":
        factory = lambda: FakeBrowser()  # noqa: E731
    else:
        try:
            timeout_ms = max(3000, int(os.getenv("BROWSER_TIMEOUT_MS", "15000")))
        except ValueError:
            timeout_ms = 15000
        factory = lambda: PlaywrightBrowser(headless=True, timeout_ms=timeout_ms)  # noqa: E731
    gui_endpoint = os.getenv("GUI_PLUS_ENDPOINT", "").strip()
    gui_plus = (
        HttpGuiPlus(gui_endpoint, os.getenv("GUI_PLUS_TOKEN", ""))
        if gui_endpoint else None
    )
    return TaskManager(
        browser_factory=factory,
        policy=policy,
        gui_plus=gui_plus,
        background=background,
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="browser-agent HTTP 任务服务")
    ap.add_argument("--host", default=os.getenv("BROWSER_AGENT_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.getenv("BROWSER_AGENT_PORT", "8780")))
    args = ap.parse_args(argv)
    token = os.getenv("BROWSER_AGENT_TOKEN", "")
    background = os.getenv("BROWSER_AGENT_BACKGROUND", "1") not in ("0", "false", "off")
    manager = manager_from_env(background=background)
    server = make_server(manager, host=args.host, port=args.port, token=token)
    print(f"[browser-agent] http listening on {args.host}:{server.server_address[1]}",
          file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
