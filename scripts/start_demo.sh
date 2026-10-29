#!/bin/bash
# 起本地服务 + 公网隧道（localhost.run，零安装、免注册）
# 用法: bash ~/quant-projects/scripts/start_demo.sh
set -u
ROOT="$HOME/quant-projects/quant-framework"
LOG="$HOME/quant-projects/tunnel_localhostrun.log"
UV="/Users/apple/.hermes/bin/uv"

# 1) 后端
if curl -s -o /dev/null --max-time 3 http://127.0.0.1:8765/api/health; then
  echo "后端已在 8765 运行"
else
  echo "启动后端…"
  (cd "$ROOT" && nohup "$UV" run python scripts/serve_app.py > "$HOME/quant-projects/serve_app.log" 2>&1 &)
  for i in $(seq 1 20); do
    curl -s -o /dev/null --max-time 2 http://127.0.0.1:8765/api/health && break
    sleep 1
  done
fi

# 2) 防睡眠（合盖仍会断，插电+不合盖才稳）
pgrep -x caffeinate >/dev/null || (nohup caffeinate -is >/dev/null 2>&1 &)

# 3) 隧道
pkill -f "localhost.run" 2>/dev/null
: > "$LOG"
nohup ssh -o StrictHostKeyChecking=accept-new -o ServerAliveInterval=30 \
      -R 80:localhost:8765 nokey@localhost.run > "$LOG" 2>&1 &

for i in $(seq 1 30); do
  url=$(grep -oE "https://[a-z0-9]+\.lhr\.life" "$LOG" | head -1)
  [ -n "$url" ] && break
  sleep 1
done

echo "----------------------------------------"
[ -n "${url:-}" ] && echo "$url" > "$HOME/quant-projects/CURRENT_DEMO_URL.txt"
echo "公网地址: ${url:-未取到，看 $LOG}"
echo "登录账号: $(sed -n '1p' "$HOME/quant-projects/.gate_login.txt")"
echo "密码在  : $HOME/quant-projects/.gate_login.txt"
echo "本机地址: http://127.0.0.1:8765/  （管理员号在 .admin_login.txt）"
echo "----------------------------------------"

# 顺手把本机页面打开
[ -n "${url:-}" ] && open "http://127.0.0.1:8765/"
