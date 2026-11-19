#!/bin/sh
# 定时回归调度器：每分钟检查一次到期计划并执行。另开一个终端运行：sh start-scheduler.sh
cd "$(dirname "$0")/backend" || exit 1
PY=python3
command -v python3.12 >/dev/null 2>&1 && PY=python3.12
# 优先用后端 venv 的 python（与 start-dev.sh 同一解释器），没有再回退
[ -x ./.venv/bin/python ] && PY=./.venv/bin/python
echo "调度器已启动（每 60 秒检查一次，Ctrl+C 停止）"
while true; do
  $PY manage.py run_due_plans
  sleep 60
done
