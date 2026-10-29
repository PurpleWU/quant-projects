#!/bin/bash
# 关掉公网隧道（后端可留可关）
# 用法: bash ~/quant-projects/scripts/stop_demo.sh [--all]
set -u
pkill -f "localhost.run" 2>/dev/null && echo "隧道已关闭" || echo "隧道没在跑"
if [ "${1:-}" = "--all" ]; then
  pkill -f "scripts/serve_app.py" 2>/dev/null && echo "后端已关闭" || echo "后端没在跑"
  pkill -x caffeinate 2>/dev/null && echo "已恢复睡眠策略"
fi
