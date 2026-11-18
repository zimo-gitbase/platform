#!/bin/sh
# TS 新后端的定时计划调度器：每 60 秒调用一次 run-due-plans，
# 到期的定时回归计划会被执行（与 Django 版 start-scheduler.sh 二选一，勿同时跑）。
cd "$(dirname "$0")/api" || exit 1
echo "计划调度器启动（每 60 秒检查一次到期计划，Ctrl+C 停止）"
while true; do
  node dist/run-due-plans.js || echo "[scheduler] 本轮执行异常，继续下一轮"
  sleep 60
done
