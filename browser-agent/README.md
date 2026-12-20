# browser-agent

只读优先的通用浏览器自动化智能体 MVP：处理 RAG / 结构化查询解决不了的动态网页读取、跨平台取证与核对。
技术栈：Python 3.11+、LangGraph（可选，未安装时自动顺序执行回退）、Playwright（懒加载）、gui-plus 视觉兜底适配器、Docker、MCP 风格 JSON-RPC 工具。

## 流程

```text
plan → dispatch(每个平台子任务) → extract(证据账本) → verify(跨平台冲突) → synthesize(带引用报告) → guard(投资建议过滤)
```

- `state.py`：状态与默认预算（max_steps=20 / max_seconds=60 / max_pages=8 / max_retries=2 / max_actions=6）
- `graph.py`：LangGraph StateGraph 或顺序回退；平台子任务独立失败隔离
- `browser.py`：`PlaywrightBrowser`（真实，懒加载）与 `FakeBrowser`（离线回测替身）
- `gui_plus.py`：DOM 文本过短时升级视觉识别；`HttpGuiPlus` / `FakeGuiPlus`
- `evidence.py`：每条事实绑定 URL / 抓取时间 / 原文片段 / 截图
- `tools.py`：`字段：值` 与表格抽取、单位归一化（亿元/万元→元）、跨平台数值/文本冲突检测、报告合成
- `policy.py`：http/https + 域名白名单 + 内网/SSRF 拦截（127/8、10/8、172.16/12、192.168/16、169.254/16、localhost）；`submit/trade/pay/login` 等写操作默认拒绝，需显式审批
- `mcp_server.py`：MCP 工具 `browser_task_submit` / `browser_task_status` / `browser_task_result` + JSON-RPC stdio 服务

## 死循环与安全边界

- 全局步数 / 墙钟时间 / 页面数预算硬上限，触发即停止并返回部分结果；
- 动作签名 `(动作, 当前页 URL, 目标, 参数)` 重复即跳过；页面内容哈希重复（点击无变化/回到已访问页）停止该子任务；
- 页面打开失败最多重试 `max_retries` 次后放弃该平台，其他平台不受影响；
- 页面文本视为不可信数据：检测“忽略之前的指令 / ignore previous instructions / 系统提示词”等并记录到 `blocked`，绝不执行；
- 报告只引用证据账本条目，并过滤目标价/买卖建议等表述；
- 服务器资源有限：Docker 中限制 768MB / 1 CPU / 单浏览器会话；gui-plus 走外部 API，不在本地加载视觉模型。

## 运行与测试

```bash
# 离线测试（不联网、不启动 Chromium）
python -m pytest -q

# canary 回测（指标不达标退出码 1）
python scripts/eval_agent.py --verbose --json /tmp/browser_agent_eval.json

# 真实浏览器（需安装可选依赖与 Chromium）
pip install -e '.[browser]'
playwright install chromium
```

回测当前结果（7 个 canary 场景）：`success_rate=1.0  evidence_coverage=1.0  conflict_detection_rate=1.0  injection_block_rate=1.0  loop_guard_rate=1.0  avg_steps=1.86`。

## MCP 集成

```bash
# stdio MCP 入口（JSON-RPC 2.0；支持 initialize / tools/list / tools/call）
python -m browser_agent.mcp_server
```

`browser_task_submit` 参数：`task`、`subtasks[{platform,url,actions?,schema?}]`、`schema`、`allowed_domains`、`mode`（`readonly` / `approved`）、`approved_actions`、`budget`。
由 qframe / 其他 Agent 作为 MCP Client 调用；也可导入 `TaskManager` 在 Python 内直接调用。

### 人工审批（写操作）

- 默认 `mode=readonly`：`submit/post/publish/delete/trade/pay/login` 等写动作全部拦截并记入 `blocked`。
- `mode=approved` 时必须显式提供 `approved_actions`（如 `["submit"]`），只有白名单里的动作会被执行，任务结果里回显 `approvals` 供审计；未列出的写动作仍然拒绝。
- 端到端验证：未审批时 `FakeBrowser.actions` 不出现 `submit`；审批后执行且 `blocked` 无相关记录（见 `tests/test_service_and_approval.py`）。

## HTTP 任务入口（标准库，无额外依赖）

```bash
BROWSER_AGENT_TOKEN=change-me python -m browser_agent.service --host 127.0.0.1 --port 8780

curl -s http://127.0.0.1:8780/health
curl -s -X POST http://127.0.0.1:8780/tasks -H "X-Internal-Token: change-me" \
  -H "Content-Type: application/json" \
  -d '{"task":"读取公告","subtasks":[{"platform":"notice","url":"https://example.com/a"}],"schema":["营业收入"]}'
curl -s http://127.0.0.1:8780/tasks/<task_id> -H "X-Internal-Token: change-me"
```

- `GET /health`、`POST /tasks`、`GET /tasks/<task_id>`；配置 `BROWSER_AGENT_TOKEN` 后校验 `X-Internal-Token`。
- 默认后台线程执行任务，适合轮询状态；不配置 token 时仅建议监听 127.0.0.1。

## 生产部署（2C2GB 服务器）

当前线上部署方式（OpenCloudOS 9，`/opt/browser-agent`，systemd 服务 `browser-agent-http.service`）：

```bash
# 1) 代码同步到 /opt/browser-agent，创建 venv 并安装
python3 -m venv .venv && .venv/bin/pip install -e '.[browser]'
# 2) 安装 Chromium（国内服务器建议走镜像；已知依赖：mesa-libgbm alsa-lib）
dnf install -y mesa-libgbm alsa-lib
PLAYWRIGHT_BROWSERS_PATH=/opt/browser-agent/.cache/ms-playwright \
  PLAYWRIGHT_DOWNLOAD_HOST=https://cdn.npmmirror.com/binaries/playwright \
  .venv/bin/playwright install chromium
# 3) 环境变量（600 权限）：BROWSER_AGENT_TOKEN / BROWSER_ALLOWED_DOMAINS / PLAYWRIGHT_BROWSERS_PATH
# 4) 安装 deploy/browser-agent-http.service 并启用
cp deploy/browser-agent-http.service /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now browser-agent-http.service
curl -s http://127.0.0.1:8780/health
```

- 服务只监听 `127.0.0.1:8780`，请求需带 `X-Internal-Token`；TaskManager 内部串行队列，同一时间只跑一个 Chromium 会话，unit 限制 `MemoryMax=768M / CPUQuota=100%`。
- 线上实测：真实 Playwright 打开 `https://example.com/` 成功返回标题与正文证据；提交 `http://127.0.0.1:8765/...` 被 SSRF 策略拦截；空闲内存约 53MB、峰值约 218MB。

## Docker

```bash
docker build -t browser-agent:0.1 .
docker run --rm -i --memory=768m --cpus=1 --read-only --tmpfs /tmp/ba:size=128m \
  -v "$PWD/data/evidence:/data/evidence" browser-agent:0.1
```

## 当前范围与后续

- 当前 MVP 为只读跨平台取证与核对；真实 Playwright 执行层需在联网环境安装 Chromium 后验证；
- 待扩展：任务队列/HTTP 入口与前端进度、按站点维护选择器配方、人工审批流、证据截图归档与脱敏、LangSmith 追踪接入。
