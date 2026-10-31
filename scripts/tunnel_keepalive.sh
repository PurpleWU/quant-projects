#!/bin/bash
# localhost.run 隧道守护：断线自动重连，并把当前公网地址写进 CURRENT_DEMO_URL.txt
# 用法: nohup bash ~/quant-projects/scripts/tunnel_keepalive.sh > ~/quant-projects/tunnel_keepalive.log 2>&1 &
set -u
LOG="$HOME/quant-projects/tunnel_localhostrun.log"
URL_FILE="$HOME/quant-projects/CURRENT_DEMO_URL.txt"

while true; do
  : > "$LOG"
  ssh -o StrictHostKeyChecking=accept-new -o ServerAliveInterval=20 -o ServerAliveCountMax=3 \
      -o ExitOnForwardFailure=yes -R 80:localhost:8765 nokey@localhost.run > "$LOG" 2>&1 &
  pid=$!

  url=""
  for i in $(seq 1 40); do
    url=$(grep -oE 'https://[a-z0-9]+\.lhr\.life' "$LOG" 2>/dev/null | tail -1)
    [ -n "$url" ] && break
    kill -0 "$pid" 2>/dev/null || break
    sleep 1
  done

  if [ -n "$url" ]; then
    echo "$url" > "$URL_FILE"
    echo "[$(date '+%H:%M:%S')] 隧道就绪: $url"
  else
    echo "[$(date '+%H:%M:%S')] 没拿到地址，10 秒后重试"
  fi

  # 同一 ssh 会话内 localhost.run 可能在重连时换域名，持续盯日志并同步
  (
    while kill -0 "$pid" 2>/dev/null; do
      u=$(grep -oE 'https://[a-z0-9]+\.lhr\.life' "$LOG" 2>/dev/null | tail -1)
      if [ -n "$u" ] && [ "$u" != "$(cat "$URL_FILE" 2>/dev/null)" ]; then
        echo "$u" > "$URL_FILE"
        echo "[$(date '+%H:%M:%S')] 域名变更: $u"
      fi
      sleep 2
    done
  ) &

  wait "$pid"
  echo "[$(date '+%H:%M:%S')] 隧道断开，3 秒后重连"
  sleep 3
done
