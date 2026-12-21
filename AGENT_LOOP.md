# Agent 观点闭环（每日自动跑）

> 一句话：**invest-agent 每天对固定 6 只标的出观点 → 写进 qframe 的 append-only 台账 → T+5/10/20 自动按超额对账 → 生成一份可公示的记分卡。**
> 换机器、换助手，读完这一页就能接着跑，不依赖上一台机器的记忆。

## 1. 现在是什么状态（2026-12-20 首次跑通）

| 项 | 数值 |
|---|---|
| 台账观点 | 6 条（2026-12-18 行情日），看多 2 / 看空 3 / 震荡 1 |
| 已对账 | 0 条（T+5 最早 2026-12-25 到期） |
| 记分卡 | `reports/agent_scorecard.md`，样本 < 20 条时只报数不下结论 |
| 定时任务 | `com.qframe.agentloop`，每天 19:30（在 18:30 的 `com.qframe.refresh` 之后） |
| 单次成本 | qwen-plus 约 ¥0.01/份，6 只/天 ≈ **¥0.06** |

## 2. 流水线

```
qframe 刷行情（6 只 + 基准 sh000300，新浪优先）
   → 记账日 = 基准最后一根日线（不是"今天"，上午跑不会记出空样本）
   → invest-agent 读同一份缓存出简报（AGENT_STANCE=commit，禁止用"震荡"逃避判断）
   → 结构化结论写 agent_view（append-only，同一标的当天只留第一条）
   → 每日 fill：观点日 + T+5/10/20 相对沪深300 的实际/基准/超额/是否命中
   → scripts/agent_scorecard.py 渲染记分卡
```

**时点行为**：早上或非交易日跑，脚本会刷新缓存、对账、出卡，但**不生成观点**（今天还没有日线），日志里写明"跳过生成"；
19:30 定时任务跑时当天日线已在，正常采样。要强制补跑用 `AGENT_LOOP_FORCE=1`，此时记账日退到上一个有日线的交易日。

## 3. 文件清单

| 路径 | 作用 |
|---|---|
| `scripts/agent_loop.sh` | 唯一入口：刷行情 → 生成 → 对账 → 记分卡 |
| `scripts/agent_loop_symbols.txt` | 标的清单，一行「带前缀代码 关键词」，改这里就换池子 |
| `scripts/com.qframe.agentloop.plist` | launchd 定时任务（模板在仓库，实际加载到 `~/Library/LaunchAgents/`） |
| `quant-framework/data/demo/watch_agent_loop.csv` | 闭环专用自选清单，给 `daily_snapshot --task fetch` 刷行情用 |
| `quant-framework/scripts/agent_scorecard.py` | 记分卡生成器 |
| `reports/agent_scorecard.md` | 记分卡（入库，可对外） |
| `reports/agent_loop_YYYYMMDD_HHMM.log` | 每次运行的完整日志（本地保留，不入库） |
| `reports/launchd_agentloop.{out,err}.log` | launchd 自己的 stdout/stderr |
| `quant-framework/data/qframe.db` | 表 `agent_view` / `agent_view_review` |

## 4. 常用命令

```bash
# 手动跑一轮（收盘后任意时间）
bash ~/Projects/quant-projects/scripts/agent_loop.sh

# 只跑一只（调试）
bash ~/Projects/quant-projects/scripts/agent_loop.sh sh518880

# 周末/节假日补跑（默认非交易日跳过生成）
AGENT_LOOP_FORCE=1 bash ~/Projects/quant-projects/scripts/agent_loop.sh

# 换一份标的清单
AGENT_LOOP_SYMBOLS=/path/to/list.txt bash ~/Projects/quant-projects/scripts/agent_loop.sh

# 用宽松口径（允许模型随意喊震荡，默认是 commit）
AGENT_STANCE=free bash ~/Projects/quant-projects/scripts/agent_loop.sh

# 只对账 + 出卡，不生成观点
cd ~/Projects/quant-projects/quant-framework
.venv/bin/python -m qframe.review.agent_views fill
.venv/bin/python scripts/agent_scorecard.py

# 看某周期命中率
.venv/bin/python -m qframe.review.agent_views report --horizon 10
```

## 5. 口径（不要自己另立一套）

| 项 | 口径 |
|---|---|
| 收益基准 | 相对 **沪深300（sh000300）超额**，不是绝对涨跌 |
| 命中判定 | 看多：超额 > 0；看空：超额 < 0 |
| 震荡 | 不进方向命中率分母；单独报「\|超额\| ≤ 2% 的占比」，阈值未标定前只作描述 |
| 到期口径 | 观点日 + 5/10/20 个**交易日**；行情不足顺延，不用自然日凑 |
| 样本门槛 | 已对账方向性观点 < 20 条时，记分卡只报数、不下结论 |
| 记账纪律 | `agent_view` append-only，冲突不覆盖；同一标的同一天只留第一次 |

## 6. 换机器怎么装（5 步）

```bash
# 1. 两个仓库就位（脚本里写死了 ~/Projects 下的路径，换目录要同步改 agent_loop.sh 顶部）
cd ~/Projects
git clone <quant-projects> && git clone <invest-agent>

# 2. 两个 venv
cd ~/Projects/quant-projects/quant-framework && uv sync
cd ~/Projects/invest-agent && uv sync        # 或 python -m venv .venv && .venv/bin/pip install -e .

# 3. 填 LLM key（invest-agent/.env，DashScope 兼容模式）
cp ~/Projects/invest-agent/.env.example ~/Projects/invest-agent/.env

# 4. 先手动跑一轮，确认 6 条观点入账
bash ~/Projects/quant-projects/scripts/agent_loop.sh

# 5. 装定时任务
cp ~/Projects/quant-projects/scripts/com.qframe.agentloop.plist ~/Library/LaunchAgents/
launchctl load -w ~/Library/LaunchAgents/com.qframe.agentloop.plist
launchctl list | grep agentloop
```

也可以不用 launchd，crontab 一行等价：

```
30 19 * * * /bin/bash /Users/apple/Projects/quant-projects/scripts/agent_loop.sh >> /Users/apple/Projects/quant-projects/reports/agent_loop_cron.log 2>&1
```

## 7. 排错

| 现象 | 原因 | 处理 |
|---|---|---|
| `东财 push2 限流` + `新浪未返回` | 带前缀代码直接传给 akshare（已修 `data.py` 的 `_code()`）；或 IP 被限流 | 等 5–40 分钟；优先让 qframe 缓存先刷（脚本第 1 步会自动做） |
| 台账 0 条、日志写「未能提取明确方向」 | LLM 没按 `方向：X；置信度：Y` 模板写 | 已加解析兼容（缺冒号/偏多/看涨等）；仍失败就看报告「综合观点」首句 |
| 台账写不进去 | 数值校验未通过（报告里出现了行情/快讯里没有的数字） | 属正常保护，改 `QFRAME_LEDGER_FORCE=1` 强写会污染样本，不建议 |
| 非交易日 / 上午跑没有新观点 | 设计如此：记账日取基准最后一根日线，当天没日线就不采样，避免记出空样本 | 要补跑用 `AGENT_LOOP_FORCE=1` |
| `unbound variable: DAY…` | shell 里 `$VAR` 紧跟中文被当成变量名 | 已全部改成 `${VAR}`；新增脚本照此写 |
| 记分卡一直"样本不足" | T+5 还没到期，或方向性观点 < 20 条 | 正常，约 4 周（20 个交易日）后自动转成结论 |
| 时间对不上 | 机器时区不是 Asia/Shanghai | 台账按本地日期记账，务必保证时区正确 |

## 8. 和别的模块的边界

- **只读 qframe**：`agent_loop.sh` 不写 `symbol_*` 表，判定/风险/推荐的对账仍归 `daily_snapshot --task review`。
- **记分卡不是产品结论页**：它衡量的是 invest-agent 的公开观点，不是 qframe 工作台对用户的判定。
- **对外发布前**：记分卡里的"样本不足"字样不要删——这是这套东西唯一值钱的地方。
