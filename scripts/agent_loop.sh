#!/bin/bash
# Agent 观点闭环：每日收盘后跑一批标的 → 写 qframe 台账 → T+5/10/20 对账 → 记分卡
#
# 用法：
#   bash ~/Projects/quant-projects/scripts/agent_loop.sh                 # 跑清单里全部标的
#   bash ~/Projects/quant-projects/scripts/agent_loop.sh sh518880        # 只跑指定标的（调试用）
#   AGENT_LOOP_SYMBOLS=/path/to/other.txt bash .../agent_loop.sh         # 换清单
#   AGENT_STANCE=free bash .../agent_loop.sh                             # 用宽松口径（允许随便喊震荡）
#
# 依赖：invest-agent/.venv、quant-framework/.venv、sqlite3
# 状态：非交易日只做对账与记分卡，不生成新观点（省 token）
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

step() { echo "===== [$(date '+%H:%M:%S')] $* ====="; }

[ -x "$PY_QF" ] || { echo "找不到 qframe venv: $PY_QF" >&2; exit 2; }
[ -x "$PY_IA" ] || { echo "找不到 invest-agent venv: $PY_IA" >&2; exit 2; }

# ---- 交易日判断：非交易日跳过生成，但仍对账 ----
DAY="$("$PY_QF" -c "
from datetime import date
from qframe.data.market_cache import market_day
d = market_day()
print(str(d)[:10] if d else '')
" 2>/dev/null || echo "")"
TODAY="$(date +%Y-%m-%d)"
if [ -z "$DAY" ]; then
  echo "[警告] 取不到交易日，按今天处理" >&2
  DAY="$TODAY"
fi

OK=0; FAIL=0; SKIP=0; GATE=0

{
  step "0/4 交易日 ${DAY}（今天 ${TODAY}）｜口径 AGENT_STANCE=$AGENT_STANCE"

  if [ "$DAY" != "$TODAY" ] && [ "${AGENT_LOOP_FORCE:-0}" != "1" ]; then
    step "1/4 非交易日，跳过观点生成（清单 ${SYMBOLS}；要补跑设 AGENT_LOOP_FORCE=1）"
  elif [ ! -f "$SYMBOLS" ]; then
    step "1/4 ❌ 清单不存在：$SYMBOLS"
    GATE=2
  else
    step "1/4 刷新闭环标的行情（qframe 唯一事实源：6 只 + 基准 sh000300）"
    # 行情统一由 qframe 刷：invest-agent 直接读这份缓存，保证与工作台、对账是同一个收盘价。
    # 失败不阻断生成（invest-agent 自身还有缓存/东财/新浪三级降级）。
    ( cd "$QF" && "$PY_QF" scripts/daily_snapshot.py --task fetch \
        --csv data/demo/watch_agent_loop.csv ) || echo "  [警告] 行情刷新有失败，继续用现有缓存"

    step "2/4 生成观点（清单 ${SYMBOLS}，单只超时 ${TIMEOUT_SEC}s）"
    while read -r sym kw _rest; do
      case "${sym:-}" in ""|\#*) continue ;; esac
      if [ ! -z "${1:-}" ] && [ "$sym" != "$1" ]; then continue; fi

      # 台账里今天已有该标的观点 → 跳过，不重复烧 token
      if sqlite3 "$DB" "select 1 from agent_view where symbol='$sym' and day='$DAY' limit 1" 2>/dev/null | grep -q 1; then
        echo "  · $sym 今日已有观点，跳过"
        SKIP=$((SKIP + 1))
        continue
      fi

      echo "  · $sym ${kw:-} 开始 $(date '+%H:%M:%S')"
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
        echo "  ❌ $sym 超时（${TIMEOUT_SEC}s）"
        FAIL=$((FAIL + 1))
      else
        echo "  ❌ $sym 失败（退出码 ${rc}）"
        FAIL=$((FAIL + 1))
      fi
    done < "$SYMBOLS"
  fi

  step "3/4 对账回填（T+5/10/20）"
  ( cd "$QF" && "$PY_QF" -m qframe.review.agent_views fill ) || GATE=2

  step "4/4 记分卡"
  ( cd "$QF" && "$PY_QF" scripts/agent_scorecard.py --horizon 5 \
      --out "$REPORTS/agent_scorecard.md" ) || GATE=2

  step "完成：生成 $OK / 跳过 $SKIP / 失败 $FAIL"
} 2>&1 | tee "$LOG"

echo "日志: $LOG"
echo "记分卡: $REPORTS/agent_scorecard.md"
[ "$GATE" -eq 2 ] && exit 2
[ "$FAIL" -gt 0 ] && exit 1
exit 0
