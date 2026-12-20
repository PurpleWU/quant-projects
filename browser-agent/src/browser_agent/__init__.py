"""通用浏览器自动化智能体（只读优先 MVP）。

模块划分：
  - policy: 域名白名单 / SSRF 拦截 / 写操作审批
  - browser: Playwright 执行层（懒加载）+ FakeBrowser 离线回测替身
  - gui_plus: 视觉兜底适配器（DOM 不可读时升级）
  - evidence: 证据账本（每条事实必须绑定 URL/时间/原文片段）
  - tools: 结构化抽取、单位归一化、跨平台冲突检测、报告合成
  - graph: LangGraph 或顺序回退编排（计划 → 平台子任务 → 抽取 → 校验 → 合成 → 守卫）
  - mcp_server: MCP 工具与最小 JSON-RPC stdio 服务
  - evaluator: canary 回测指标
"""

__all__ = ["__version__"]
__version__ = "0.1.0"
