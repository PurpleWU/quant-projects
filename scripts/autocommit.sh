#!/bin/bash
# 自动提交：仓库有改动就按时间戳提交一次，不需要人工 git add/commit
# 由 launchd 每 5 分钟触发一次（com.qframe.autocommit），也可手动跑：bash ~/quant-projects/scripts/autocommit.sh
#
# 安全边界：
# - 只碰下面 REPOS 里列出的仓库，不会遍历整个家目录
# - 遵守各仓库自己的 .gitignore（凭据、缓存、构建产物已在里面）
# - 不自动 push：远端推送仍然人工确认
# - 单个文件 >50MB 的不提交，写进日志提醒
set -u
REPOS=(
  "$HOME/quant-projects"
  "$HOME/quant-projects/quant-framework"
  "$HOME/quant-projects/quant"
)
LOG="$HOME/quant-projects/reports/autocommit.log"
mkdir -p "$(dirname "$LOG")"

say(){ echo "[$(date '+%F %T')] $*" >> "$LOG"; }

for repo in "${REPOS[@]}"; do
  [ -d "$repo/.git" ] || continue
  cd "$repo" || continue

  # 有 .git/index.lock 说明另一个 git 正在跑（IDE、别的终端），这次跳过，别抢锁
  if [ -f .git/index.lock ]; then
    say "$repo 跳过：git 正忙（index.lock）"
    continue
  fi

  dirty=$(git status --porcelain 2>/dev/null)
  [ -z "$dirty" ] && continue

  # 大文件挡一下：>50MB 的不进版本库
  big=$(git status --porcelain 2>/dev/null | awk '{print $NF}' | while read -r f; do
          [ -f "$f" ] && [ "$(stat -f%z "$f" 2>/dev/null || echo 0)" -gt 52428800 ] && echo "$f"
        done)
  [ -n "$big" ] && say "$repo 检测到大文件（>50MB），跳过不提交：$(echo "$big" | tr '\n' ' ')"
  git add -A 2>/dev/null
  for f in $big; do git reset -q -- "$f" 2>/dev/null; done

  staged=$(git diff --cached --name-only 2>/dev/null)
  [ -z "$staged" ] && continue

  n=$(echo "$staged" | wc -l | tr -d ' ')
  files=$(echo "$staged" | head -5 | tr '\n' ' ')
  msg="chore(auto): ${n} 个文件改动 $(date '+%m-%d %H:%M')

自动提交（scripts/autocommit.sh，launchd 每 5 分钟）：
${files}$([ "$n" -gt 5 ] && echo "… 等 ${n} 个文件")"

  # 用仓库自己的 user.name/email（已设为仓库所有者）；不要再硬编码本地身份，
  # 否则推到 Gitee 的提交会显示成 apple <apple@local>。
  if git commit -q -m "$msg" 2>>"$LOG"; then
    sha=$(git rev-parse --short HEAD)
    say "$repo 已提交 ${sha}（${n} 个文件）"
  else
    say "$repo 提交失败，看上面的报错"
  fi
done
