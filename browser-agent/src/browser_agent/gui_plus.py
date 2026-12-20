"""gui-plus 视觉兜底适配器：DOM/无障碍树读不到内容时（Canvas、图表、Shadow DOM）升级。

【为什么这样设计】服务器只有 2C2GB，不能在本地跑视觉大模型；这里只定义 HTTP 适配器
  与离线 Fake 实现，真实推理交给外部 gui-plus 服务，超时/失败时 fail-soft 返回空，
  不影响已抽取的其他平台结果。
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Protocol


class GuiPlusAdapter(Protocol):
    """视觉兜底接口：输入截图路径，返回识别出的文本/结构化描述。"""

    def read_screenshot(self, path: str, *, prompt: str = "") -> str: ...

    def locate(self, path: str, target: str) -> dict: ...


class HttpGuiPlus:
    """通过 HTTP 调用外部 gui-plus 服务；未配置 endpoint 时直接返回空。"""

    def __init__(self, endpoint: str = "", token: str = "", timeout: float = 15.0):
        self.endpoint = (endpoint or "").rstrip("/")
        self.token = token
        self.timeout = timeout

    def _post(self, path: str, payload: dict) -> dict:
        if not self.endpoint:
            return {}
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        req = urllib.request.Request(
            f"{self.endpoint}{path}",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            return data if isinstance(data, dict) else {}
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            return {}

    def read_screenshot(self, path: str, *, prompt: str = "") -> str:
        data = self._post("/read", {"path": path, "prompt": prompt})
        return str(data.get("text") or "")

    def locate(self, path: str, target: str) -> dict:
        data = self._post("/locate", {"path": path, "target": target})
        return data if isinstance(data, dict) else {}


class FakeGuiPlus:
    """离线测试用：按截图路径或预设文本返回识别结果，并记录调用次数。"""

    def __init__(self, texts: dict[str, str] | None = None, default: str = ""):
        self.texts = dict(texts or {})
        self.default = default
        self.calls: list[str] = []

    def read_screenshot(self, path: str, *, prompt: str = "") -> str:
        self.calls.append(path)
        return self.texts.get(path, self.default)

    def locate(self, path: str, target: str) -> dict:
        self.calls.append(path)
        return {"found": False}
