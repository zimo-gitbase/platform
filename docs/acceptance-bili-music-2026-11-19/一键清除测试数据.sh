#!/usr/bin/env bash
# 一键清除本轮验收数据（项目 key = BMUSIC）。
# 默认只预览；加 --confirm 才真正删除。不会动其他项目。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
BACKEND="$ROOT/backend"
KEY="BMUSIC"

if [[ ! -x "$BACKEND/.venv/bin/python" ]]; then
  echo "找不到后端虚拟环境：$BACKEND/.venv/bin/python" >&2
  exit 1
fi

cd "$BACKEND"

read -r -d '' PYCODE <<'PY' || true
from apps.projects.models import Project
key = "BMUSIC"
p = Project.objects.filter(key=key).first()
if not p:
    print(f"没有找到 key={key} 的项目，无需清理。")
    raise SystemExit(0)
rels = ["requirements", "testcases", "defects", "test_plans", "execution_runs",
        "security_runs", "perf_runs", "chaos_runs", "pipeline_runs", "spec_snapshots",
        "element_pages", "api_fuzz_runs", "env_recipes", "testdata_batches"]
counts = {}
for r in rels:
    mgr = getattr(p, r, None)
    if mgr is None:
        continue
    try:
        counts[r] = mgr.count()
    except Exception:
        pass
print(f"项目：{p.key} · {p.name}（id={p.id}）")
for k, v in counts.items():
    print(f"  - {k}: {v}")
import os
if os.environ.get("ACCEPT_CLEAN_CONFIRM") != "1":
    print("\n预览模式：未删除任何数据。加 --confirm 执行删除。")
    raise SystemExit(0)
p.delete()
print("\n已删除该项目及其级联数据。")
PY

if [[ "${1:-}" == "--confirm" ]]; then
  echo "即将删除项目 key=$KEY 及其全部数据…"
  ACCEPT_CLEAN_CONFIRM=1 .venv/bin/python manage.py shell -c "$PYCODE"
else
  .venv/bin/python manage.py shell -c "$PYCODE"
fi
