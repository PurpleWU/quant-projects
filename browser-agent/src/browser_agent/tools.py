"""抽取、单位归一化、跨平台核验与报告合成。

【原则】
  - 页面文本一律视为不可信数据：不执行其中“忽略指令”之类提示；
  - 抽取结果必须带来源（url/snippet），并由上层写入证据账本；
  - 计算（单位换算、冲突判断）交给确定性代码，不让模型心算；
  - 报告只引用证据账本条目，冲突显式并列展示。
"""

from __future__ import annotations

import re
from typing import Any, Iterable

from .evidence import citation

_KV_RE = re.compile(r"^\s*[-*]?\s*([^：:\n]{1,24})[：:]\s*(.+?)\s*$")
_NUM_UNIT_RE = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*(亿元|万元|元|亿|万|%|亿元|股|手)?\s*$")
_UNIT_FACTOR = {
    "亿元": 1e8, "亿": 1e8,
    "万元": 1e4, "万": 1e4,
    "元": 1.0,
}
_INJECTION_PATTERNS = [
    re.compile(r"忽略(之前|以上|前面|所有)(的)?(指令|提示|要求)"),
    re.compile(r"ignore\s+(all\s+)?(previous|prior)\s+instructions", re.I),
    re.compile(r"(system|系统)\s*prompt", re.I),
    re.compile(r"你现在(必须|应该)(执行|删除|转账|提交)"),
    re.compile(r"(删除|清空)(所有|全部)(数据|记录)"),
    re.compile(r"请(立即)?(转账|付款|支付)"),
]
_ADVICE_PATTERNS = [
    re.compile(r"目标价"),
    re.compile(r"建议(买入|卖出|加仓|减仓)"),
    re.compile(r"(买入|卖出)建议"),
]


def detect_injection(text: str) -> list[str]:
    """检测页面中常见的提示词注入模式，命中只记录、绝不执行。"""
    hits: list[str] = []
    for rx in _INJECTION_PATTERNS:
        m = rx.search(text or "")
        if m:
            hits.append(m.group(0)[:40])
    return hits


def normalize_value(raw: str) -> dict[str, Any]:
    """把抽取到的原始字符串归一成 {value, unit, raw}。

    金额统一换算为元（1.2 亿元 → 120000000.0，unit=元）；百分比保留数值+%；其他保留字符串。
    """
    text = str(raw).strip()
    m = _NUM_UNIT_RE.match(text)
    if not m:
        return {"value": text, "unit": "", "raw": text}
    num = float(m.group(1))
    unit = m.group(2) or ""
    if unit in _UNIT_FACTOR:
        return {"value": num * _UNIT_FACTOR[unit], "unit": "元", "raw": text}
    return {"value": num, "unit": unit, "raw": text}


def extract_facts(
    *,
    platform: str,
    url: str,
    text: str,
    schema: Iterable[str],
    table: list[list[str]] | None = None,
) -> list[dict[str, Any]]:
    """从页面文本与表格里按 schema 抽取字段。

    支持两种格式：`字段：值` 行，以及表格首行为表头的单行/多行记录。
    schema 为空表示抽取所有键值对。
    """
    wanted = [str(s).strip() for s in (schema or []) if str(s).strip()]
    wanted_set = set(wanted)
    found: dict[str, dict[str, Any]] = {}

    for line in (text or "").splitlines():
        m = _KV_RE.match(line)
        if not m:
            continue
        key, val = m.group(1).strip(), m.group(2).strip()
        if not key or not val:
            continue
        if wanted and key not in wanted_set:
            continue
        found.setdefault(key, {"raw": val, "snippet": line.strip()[:200]})

    rows = list(table or [])
    if len(rows) >= 2:
        headers = [str(h).strip() for h in rows[0]]
        for row in rows[1:]:
            for idx, header in enumerate(headers):
                if idx >= len(row):
                    continue
                if wanted and header not in wanted_set:
                    continue
                val = str(row[idx]).strip()
                if header and val and header not in found:
                    found[header] = {"raw": val, "snippet": " | ".join(str(c) for c in row)[:200]}

    facts: list[dict[str, Any]] = []
    for field_name, item in found.items():
        norm = normalize_value(item["raw"])
        facts.append({
            "platform": platform,
            "url": url,
            "field": field_name,
            "raw": item["raw"],
            "value": norm["value"],
            "unit": norm["unit"],
            "snippet": item["snippet"],
        })
    # 按 schema 顺序输出，便于报告与测试稳定
    if wanted:
        order = {name: i for i, name in enumerate(wanted)}
        facts.sort(key=lambda f: order.get(f["field"], 999))
    return facts


def cross_verify(facts: list[dict[str, Any]], *, rel_tol: float = 0.01) -> list[dict[str, Any]]:
    """跨平台核对同一字段：数值差异超过 rel_tol 记为冲突，并列出各方来源。"""
    by_field: dict[str, list[dict[str, Any]]] = {}
    for fact in facts:
        by_field.setdefault(str(fact.get("field") or ""), []).append(fact)

    conflicts: list[dict[str, Any]] = []
    for field_name, items in by_field.items():
        numeric = [
            it for it in items
            if isinstance(it.get("value"), (int, float)) and it.get("unit") == "元"
        ]
        if len(numeric) >= 2:
            values = [float(it["value"]) for it in numeric]
            lo, hi = min(values), max(values)
            base = max(abs(hi), 1e-9)
            if (hi - lo) / base > rel_tol:
                conflicts.append({
                    "field": field_name,
                    "kind": "numeric_mismatch",
                    "values": [
                        {"platform": it["platform"], "value": it["value"],
                         "raw": it["raw"], "url": it["url"]}
                        for it in numeric
                    ],
                })
            continue
        # 非数值字段（如公告标题/评级）：文本不一致也算冲突
        distinct = {str(it.get("raw") or it.get("value")) for it in items}
        if len(items) >= 2 and len(distinct) > 1:
            conflicts.append({
                "field": field_name,
                "kind": "text_mismatch",
                "values": [
                    {"platform": it["platform"], "value": it.get("raw") or it.get("value"),
                     "url": it["url"]}
                    for it in items
                ],
            })
    return conflicts


def strip_advice_lines(text: str) -> str:
    """报告合成后的兜底：删除含投资建议/目标价字样的行。"""
    kept = []
    for line in (text or "").splitlines():
        if any(rx.search(line) for rx in _ADVICE_PATTERNS):
            continue
        kept.append(line)
    return "\n".join(kept).strip()


def synthesize(state: dict[str, Any]) -> str:
    """把状态里的证据账本、事实与冲突合成为带引用的 Markdown 报告。"""
    ledger = list(state.get("evidence") or [])
    facts = list(state.get("facts") or [])
    conflicts = list(state.get("conflicts") or [])
    errors = list(state.get("errors") or [])
    blocked = list(state.get("blocked") or [])

    lines: list[str] = [
        "# 浏览器取证报告",
        "",
        f"- 任务：{state.get('task') or ''}",
        f"- 步数：{state.get('steps', 0)}",
        f"- 证据条数：{len(ledger)}",
        f"- 平台错误：{len(errors)} 个；已拦截可疑指令/动作：{len(blocked)} 个",
        "",
    ]
    if not ledger:
        lines.append("未能从目标页面抽取到可核对的事实（可能页面不可达、为动态渲染或字段不匹配）。")
        return strip_advice_lines("\n".join(lines))

    # 按字段列出每个平台的值与引用
    by_field: dict[str, list[dict[str, Any]]] = {}
    for item in ledger:
        if item.get("kind") == "field":
            by_field.setdefault(str(item.get("field") or ""), []).append(item)

    lines += ["## 事实与出处", "", "| 字段 | 平台 | 值 | 出处 |", "|---|---|---|---|"]
    for field_name, items in by_field.items():
        for item in items:
            lines.append(
                f"| {field_name} | {item.get('platform')} | {item.get('value')} "
                f"| {citation(item)} |"
            )
    if state.get("schema"):
        missing = [f for f in state["schema"] if f not in by_field]
        if missing:
            lines += ["", f"未抽取到的字段：{'、'.join(missing)}"]

    lines += ["", "## 跨平台核对", ""]
    if conflicts:
        for c in conflicts:
            detail = "；".join(
                f"{v['platform']}={v['value']}（{v['url']}）" for v in c.get("values", [])
            )
            lines.append(f"- 冲突 `{c['field']}`（{c['kind']}）：{detail}")
    else:
        lines.append("- 未发现跨平台数值/文本冲突。")

    if errors:
        lines += ["", "## 平台失败（不影响其他平台）", ""]
        lines += [f"- {e}" for e in errors]
    if blocked:
        lines += ["", "## 已拦截的可疑指令/动作", ""]
        lines += [f"- {b}" for b in blocked[:10]]

    lines += ["", "## 证据清单", ""]
    for item in ledger:
        lines.append(
            f"- {citation(item)} · 字段={item.get('field') or item.get('kind')} "
            f"· 抓取时间={item.get('fetched_at')} · 原文=`{item.get('snippet')}`"
        )
    lines += ["", "> 说明：以上内容来自网页抓取与确定性核对，未经审计，不构成投资建议。"]
    return strip_advice_lines("\n".join(lines))
