#!/bin/bash
# Cloudflare 快速隧道守护（**本机网络下不可用，留作记录/换网络再试**）
#
# 2026-11-06 实测结论：二进制装好了（2026.10.7），但 quick tunnel 在本机网络下失败——
#   ERR Register tunnel error from server side error="Unauthorized: Tunnel not found"
#   且分配到的 *.trycloudflare.com 域名 DNS 解析不出来（Could not resolve host）。
# 判断：大陆网络到 Cloudflare 边缘的 quick tunnel 注册通道不可用；命名隧道（需自有域名）
# 可能可以，但那是另一条路。默认仍用 tunnel_keepalive.sh（localhost.run）。
#
# Cloudflare 快速隧道守护：进程存活期间断线重连**不换域名**（比 localhost.run 稳）。
# 用法: nohup bash ~/quant-projects/scripts/tunnel_cloudflared.sh > ~/quant-projects/tunnel_cf.log 2>&1 &
set -u
LOG="$HOME/quant-projects/tunnel_cloudflared.log"
URL_FILE="$HOME/quant-projects/CURRENT_DEMO_URL.txt"
CF="$HOME/quant-projects/cloudflared"
TARGET="http://127.0.0.1:8765"

if [ ! -x "$CF" ]; then
  echo "缺少 cloudflared 可执行文件: $CF"
  exit 1
fi

while true; do
  : > "$LOG"
  "$CF" tunnel --url "$TARGET" --no-autoupdate --loglevel info > "$LOG" 2>&1 &
  pid=$!

  url=""
  for i in $(seq 1 60); do
    url=$(grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' "$LOG" 2>/dev/null | head -1)
    [ -n "$url" ] && break
    kill -0 "$pid" 2>/dev/null || break
    sleep 1
  done

  if [ -n "$url" ]; then
    echo "$url" > "$URL_FILE"
    echo "[$(date '+%H:%M:%S')] 隧道就绪: $url"
  else
    echo "[$(date '+%H:%M:%S')] 未取到地址，10 秒后重试"
  fi

  # cloudflared 自身会重连；只有进程真的退出才重启（重启才会换域名）
  wait "$pid"
  echo "[$(date '+%H:%M:%S')] tunnel 进程退出，3 秒后重启（域名会变）"
  sleep 3
done
