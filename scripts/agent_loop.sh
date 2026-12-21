#!/bin/bash
# Agent 观点闭环：每日收盘后跑一批标的 → 写 qframe 台账 → T+5/10/20 对账 → 记分卡
#
# 用法：
#   bash ~/Projects/quant-projects/scripts/agent_loop.sh                 # 跑清单里全部标的
#   bash ~/Projects/quant-projects/scripts/agent_loop.sh sh518880        # 只跑指定标的（调试用）
#   AGENT_LOOP_SYMBOLS=/path/to/other.txt bash .../agent_loop.sh         # 换清单
#   AGENT_STANCE=free bash .../agent_loop.sh                             # 用宽松口径（允许随便喊震荡）
#   AGENT_LOOP_FORCE=1 bash .../agent_loop.sh                            # 当天没有日线也补跑（周末/补数）
#
# 依赖：invest-agent/.venv、quant-framework/.venv、sqlite3
# 记账日 = 基准指数最后一根日线（不是"今天"）：上午跑不会记出空样本
# 退出码：0 全部成功 / 1 有标的失败 / 2 台账或记分卡失败
set -u

QF="$HOME/Projects/quant-projects/quant-framework"
IA="$HOME/Projects/invest-agent"
PROJ="$HOME/Projects/quant-projects"
REPORTS="$PROJ/reports"
DB="$QF/data/qframe.db"
PY_QF="$QF/.venv/bin/python"
PY_IA="$IA/.venv/bin/python"
SYMBOLS="${AGENT_LOOP_SYMBOLS:-$PROJ/scripts/agent_loop_symbols.txt}"
TIMEOUT_SEC="${AGENT_TIMEOUT:-480}"      # 单只标的硬超时，防一只卡死拖垮整轮
export AGENT_STANCE="${AGENT_STANCE:-commit}"

unset PYTHONPATH
export NO_PROXY='*'
export PYTHONUNBUFFERED=1
mkdir -p "$REPORTS"
LOG="$REPORTS/agent_loop_$(date +%Y%m%d_%H%M).log"
TODAY="$(date +%Y-%m-%d)"

step() { echo "===== [$(date '+%H:%M:%S')] $* ====="; }

[ -x "$PY_QF" ] || { echo "找不到 qframe venv: $PY_QF" >&2; exit 2; }
[ -x "$PY_IA" ] || { echo "找不到 invest-agent venv: $PY_IA" >&2; exit 2; }

OK=0; FAIL=0; SKIP=0; GATE=0

{
  step "0/4 今天 ${TODAY}｜口径 AGENT_STANCE=${AGENT_STANCE}｜单只超时 ${TIMEOUT_SEC}s"

  # ---- 1/4 行情：统一由 qframe 刷，invest-agent 只读同一份缓存 ----
  # 为什么要先刷：东财限流时 invest-agent 直连会失败；而且工作台与 Agent 必须是同一个收盘价。
  step "1/4 刷新闭环标的行情（清单 ${SYMBOLS} + 基准 sh000300）"
  ( cd "$QF" && "$PY_QF" scripts/daily_snapshot.py --task fetch \
      --csv data/demo/watch_agent_loop.csv ) || echo "  [警告] 行情刷新有失败，继续用现有缓存"

  # ---- 记账日：取基准指数最后一根日线 ----
  # 用 market_day() 会在交易日早上返回"今天"（日线还没生成），把空数据记成观点；
  # 用缓存最后一根日线，上午跑会自然退到上一交易日，不会产生脏样本。
  DAY="$( cd "$QF" && "$PY_QF" -c "
from qframe.data.market_cache import load_frame
print(str(load_frame('sh000300').index[-1])[:10])
" 2>/dev/null || echo "")"
  if [ -z "${DAY}" ]; then
    echo "  [警告] 取不到行情日，按今天处理" >&2
    DAY="$TODAY"
  fi
  echo "  行情日 ${DAY}"

  if [ "$DAY" != "$TODAY" ] && [ "${AGENT_LOOP_FORCE:-0}" != "1" ]; then
    step "2/4 跳过生成：今天 ${TODAY} 还没有日线（行情日 ${DAY}）"
    echo "  原因：今天未收盘 / 非交易日 / 18:30 的 refresh 未跑；要补跑设 AGENT_LOOP_FORCE=1"
  elif [ ! -f "$SYMBOLS" ]; then
    step "2/4 ❌ 清单不存在：${SYMBOLS}"
    GATE=2
  else
    step "2/4 生成观点（行情日 ${DAY}，清单 ${SYMBOLS}）"
    while read -r sym kw _rest; do
      case "${sym:-}" in ""|\#*) continue ;; esac
      if [ ! -z "${1:-}" ] && [ "$sym" != "$1" ]; then continue; fi

      # 台账里该行情日已有此标的观点 → 跳过，不重复烧 token
      if sqlite3 "$DB" "select 1 from agent_view where symbol='$sym' and day='$DAY' limit 1" 2>/dev/null | grep -q 1; then
        echo "  · ${sym} ${DAY} 已有观点，跳过"
        SKIP=$((SKIP + 1))
        continue
      fi

      echo "  · ${sym} ${kw:-} 开始 $(date '+%H:%M:%S')"
      if [ -n "${kw:-}" ]; then
        ( cd "$IA" && perl -e 'alarm shift; exec @ARGV' "$TIMEOUT_SEC" \
            "$PY_IA" -m invest_agent "$sym" --keyword "$kw" --days 120 )
      else
        ( cd "$IA" && perl -e 'alarm shift; exec @ARGV' "$TIMEOUT_SEC" \
            "$PY_IA" -m invest_agent "$sym" --days 120 )
      fi
      rc=$?
      if [ $rc -eq 0 ]; then
        OK=$((OK + 1))
      elif [ $rc -eq 142 ] || [ $rc -eq 14 ]; then
        echo "  ❌ ${sym} 超时（${TIMEOUT_SEC}s）"
        FAIL=$((FAIL + 1))
      else
        echo "  ❌ ${sym} 失败（退出码 ${rc}）"
        FAIL=$((FAIL + 1))
      fi
    done < "$SYMBOLS"
  fi

  step "3/4 对账回填（T+5/10/20，相对沪深300 超额）"
  ( cd "$QF" && "$PY_QF" -m qframe.review.agent_views fill ) || GATE=2

  step "4/4 记分卡"
  ( cd "$QF" && "$PY_QF" scripts/agent_scorecard.py --horizon 5 \
      --out "$REPORTS/agent_scorecard.md" ) || GATE=2

  step "完成：生成 ${OK} / 跳过 ${SKIP} / 失败 ${FAIL}"
} 2>&1 | tee "$LOG"

echo "日志: $LOG"
echo "记分卡: $REPORTS/agent_scorecard.md"
[ "$GATE" -eq 2 ] && exit 2
[ "$FAIL" -gt 0 ] && exit 1
exit 0
