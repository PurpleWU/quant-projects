#!/bin/bash
# 本地起项目并自动打开页面（不含公网隧道）
# 用法: bash ~/quant-projects/scripts/start.sh
set -u
ROOT="$HOME/quant-projects/quant-framework"
UV="/Users/apple/.hermes/bin/uv"
URL="http://127.0.0.1:8765/"

# 1) 后端：已经在跑就复用，没跑就拉起来
if curl -s -o /dev/null --max-time 3 http://127.0.0.1:8765/api/health; then
  echo "后端已在 8765 运行"
else
  echo "启动后端…"
  (cd "$ROOT" && nohup "$UV" run python scripts/serve_app.py > "$HOME/quant-projects/serve_app.log" 2>&1 &)
  for i in $(seq 1 30); do
    curl -s -o /dev/null --max-time 2 http://127.0.0.1:8765/api/health && break
    sleep 1
  done
fi

# 2) 健康检查通过再开浏览器，避免打开白页面
if curl -s -o /dev/null --max-time 5 http://127.0.0.1:8765/api/health; then
  echo "已就绪 → $URL"
  open "$URL"
else
  echo "后端没起来，看日志: $HOME/quant-projects/serve_app.log"
  tail -20 "$HOME/quant-projects/serve_app.log" 2>/dev/null
  exit 1
fi
