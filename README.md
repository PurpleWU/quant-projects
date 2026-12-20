# 个人量化项目

本地量化研究与交易策略工作目录（A股/ETF 为主，本金规模约 ¥1 万，风控：单笔风险 2%、止损 4%、止盈 8%、月亏 5% 停手）。

## 目录约定

| 目录 | 用途 |
|---|---|
| `data/` | 行情与基础数据（raw/ 原始、processed/ 清洗后）。大文件不入 git |
| `notebooks/` | 探索性研究、因子检验、图表 |
| `strategies/` | 策略实现，一个策略一个文件/包 |
| `backtest/` | 回测框架与回测结果输出 |
| `scripts/` | 数据抓取、定时任务、工具脚本 |
| `reports/` | 交易计划、复盘、周报 |
| `logs/` | 运行日志（不入 git） |

## 每日自动任务（launchd）

| 时点 | 任务 | 干什么 | 日志 |
|---|---|---|---|
| 18:30 | `com.qframe.refresh` → `scripts/refresh_all.sh` | 刷行情 → 判定/风险/形态入库 → 对账 → 推荐 → 报表 → selfcheck | `reports/refresh_*.log` |
| 19:30 | `com.qframe.agentloop` → `scripts/agent_loop.sh` | Agent 观点闭环：6 只标的出简报 → 写 `agent_view` 台账 → T+5/10/20 对账 → 记分卡 | `reports/agent_loop_*.log` |

```bash
launchctl list | grep qframe          # 看两个任务是否在册
bash scripts/agent_loop.sh            # 手动补跑一轮（非交易日加 AGENT_LOOP_FORCE=1）
```

**Agent 观点闭环的完整说明（口径、命令、换机器安装、排错）见 [AGENT_LOOP.md](AGENT_LOOP.md)**；
最新结果看 [reports/agent_scorecard.md](reports/agent_scorecard.md)。

## 起步建议

- 数据源：`akshare`（免 token，A股/ETF 日线）、`tushare`（需 token，数据更全）
- 环境：用 conda 单独建环境，`conda create -n quant python=3.11`
- 每个策略保持三段式：`信号生成 → 仓位/风控 → 回测输出`，风控参数写在配置文件里而不是硬编码
