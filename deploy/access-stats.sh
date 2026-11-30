#!/usr/bin/env bash
# 查看 Nginx 访问日志摘要。
# 用法：sudo bash deploy/access-stats.sh [access.log 路径]
set -euo pipefail
LOG="${1:-/home/ubuntu/agent-leaning/logs/nginx/access.log}"
if [ ! -f "$LOG" ]; then
  echo "日志不存在：$LOG" >&2
  exit 1
fi

total=$(wc -l < "$LOG")
health=$(grep -c ' /studio-api/api/health ' "$LOG" || true)
filtered=$(mktemp)
trap 'rm -f "$filtered"' EXIT
grep -v ' /studio-api/api/health ' "$LOG" > "$filtered" || true
business=$(wc -l < "$filtered")
ips=$(awk '{print $1}' "$filtered" | sort -u | wc -l)
echo "== 概览"
echo "日志：$LOG"
echo "总请求：$total（其中健康检查 $health）"
echo "业务请求：$business"
echo "业务独立 IP：$ips"
echo

echo "== 状态码（业务请求）"
awk '{print $9}' "$filtered" | sort | uniq -c | sort -nr | head -10
echo

echo "== Top IP（业务请求）"
awk '{print $1}' "$filtered" | sort | uniq -c | sort -nr | head -10
echo

echo "== Top 路径（业务请求）"
awk '{print $7}' "$filtered" | sort | uniq -c | sort -nr | head -15
echo

echo "== 按小时（业务请求）"
awk '{print $4}' "$filtered" | cut -c2-15 | sort | uniq -c | tail -24
echo

echo "== 最近 20 条（业务请求）"
tail -20 "$filtered"
