"""证据账本：把每条抽取事实绑定到 URL / 抓取时间 / 原文片段 / 截图。

【为什么存在】浏览器智能体最容易出现“读到了但说不清哪来的”，或者被页面内容
  误导。报告只允许引用账本里的条目，每条事实都必须可回溯。
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from typing import Any


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def evidence_id(platform: str, field_name: str, value: Any, url: str) -> str:
    """稳定证据编号：同平台同字段同值同 URL 只记一次。"""
    raw = f"{platform}|{field_name}|{value}|{url}"
    return "E_" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:8]


def add_evidence(
    ledger: list[dict[str, Any]],
    *,
    platform: str,
    url: str,
    field_name: str,
    value: Any,
    snippet: str = "",
    fetched_at: str = "",
    screenshot: str = "",
) -> dict[str, Any]:
    """追加一条证据；重复条目直接返回已有的那条。"""
    eid = evidence_id(platform, field_name, value, url)
    for item in ledger:
        if item.get("id") == eid:
            return item
    entry = {
        "id": eid,
        "platform": platform,
        "url": url,
        "field": field_name,
        "value": value,
        "snippet": (snippet or "").strip()[:300],
        "fetched_at": fetched_at or _now_iso(),
        "screenshot": screenshot,
    }
    ledger.append(entry)
    return entry


def ledger_by_field(ledger: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """按字段归组证据，供跨平台核验与报告引用。"""
    out: dict[str, list[dict[str, Any]]] = {}
    for item in ledger:
        out.setdefault(str(item.get("field") or ""), []).append(item)
    return out


def citation(item: dict[str, Any]) -> str:
    """把证据渲染为报告里的引用标记：[E_xxx] 平台 · 链接。"""
    return f"[{item.get('id')}] {item.get('platform')} · {item.get('url')}"
