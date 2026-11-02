#!/bin/bash
# 全功能抓数 + 计算 + 对账 + 报表：按依赖顺序串行跑，日志带时间戳
# 用法: bash ~/quant-projects/scripts/refresh_all.sh [持仓CSV] [自选CSV]
set -u
cd "$HOME/quant-projects/quant-framework" || exit 1
unset PYTHONPATH
export NO_PROXY='*'
export PYTHONUNBUFFERED=1
UV=/Users/apple/.hermes/bin/uv
HOLD="${1:-data/demo/holdings_e834c5759a3d4443.csv}"
WATCH="${2:-data/demo/watch_e834c5759a3d4443.csv}"
LOG="$HOME/quant-projects/reports/refresh_$(date +%Y%m%d_%H%M).log"

step() { echo "===== [$(date '+%H:%M:%S')] $* ====="; }

{
  step "1/7 daily_snapshot --task all（刷行情→入库→判定对账→推荐→推荐对账） 清单: $HOLD + $WATCH"
  $UV run python scripts/daily_snapshot.py --task all --csv "$HOLD" --watch "$WATCH" 2>&1 | tail -30

  step "2/7 warm_fundamentals（估值/现金流/三表预热 → 财务体检）"
  $UV run python scripts/warm_fundamentals.py --csv "$HOLD" 2>&1 | tail -12

  step "3/7 judge_trend --watch（自选池批量判定）"
  $UV run python scripts/judge_trend.py --watch 2>&1 | tail -8

  step "4/7 signal_study --watch（形态胜率统计）"
  $UV run python scripts/signal_study.py --watch 2>&1 | tail -16

  step "5/7 fetch_news（三源快讯 + 公告，覆盖持仓+自选）"
  $UV run python scripts/fetch_news.py --scope all --notices --csv "$HOLD" --csv "$WATCH" 2>&1 | tail -8

  step "6/7 recommend_report（对账报表）"
  $UV run python scripts/recommend_report.py 2>&1 | tail -10

  step "7/7 selfcheck（数据健康闸门，FAIL 则退出码非 0）"
  $UV run python scripts/selfcheck.py --csv "$HOLD" --watch "$WATCH" 2>&1
  GATE=$?

  step "全部完成"
} 2>&1 | tee "$LOG"

echo "日志: $LOG"
if [ "${GATE:-0}" -ne 0 ]; then
  echo "❌ 数据闸门未通过（selfcheck 有 FAIL），修完再谈结论"
  exit 1
fi
echo "✅ 数据闸门通过"
