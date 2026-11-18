# -*- coding: utf-8 -*-
"""
把 Django 版平台数据库全量导出为 JSON（供 TS 新后端迁移用）。
用法（在 platform/backend 目录、用后端 venv 的 python）：
    cd backend && /path/to/venv/bin/python ../api/scripts/dump_django.py > ../api/scripts/dump.json
连接哪个库由 Django settings 决定（生产默认 settings 即 Mac 上现行库）。
导出顺序按外键依赖拓扑排序，装载端按文件顺序插入即可。字段名保持 Django 的
snake_case（含 FK 的 <字段>_id），装载端负责映射到 Prisma 的 camelCase。
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "backend"))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", os.environ.get("PLATFORM_DJANGO_SETTINGS", "config.settings"))

import django  # noqa: E402

django.setup()

from django.apps import apps  # noqa: E402

PLATFORM_APPS = {
    "core", "projects", "requirements_mgmt", "testcases", "traceability",
    "codegen", "defects", "executions", "elements", "perf", "secscan", "chaos", "auth",
}


def model_deps(model):
    deps = set()
    for f in model._meta.get_fields():
        if getattr(f, "is_relation", False) and getattr(f, "many_to_one", False):
            rel = getattr(f, "related_model", None)
            if rel is not None and rel is not model:
                deps.add(rel)
    return deps


def main():
    models = [m for m in apps.get_models() if m._meta.app_label in PLATFORM_APPS]
    # 拓扑排序：被依赖者在前
    ordered, seen = [], set()
    def visit(m, stack):
        if m in seen or m in stack:
            return
        stack.add(m)
        for d in model_deps(m):
            if d in models:
                visit(d, stack)
        stack.discard(m)
        seen.add(m)
        ordered.append(m)
    for m in models:
        visit(m, set())

    out = {}
    total = 0
    for m in ordered:
        rows = list(m.objects.all().values())
        out[m.__name__] = rows
        total += len(rows)
        print(f"# {m.__name__}: {len(rows)}", file=sys.stderr)
    json.dump(out, sys.stdout, ensure_ascii=False, default=str)
    print(f"# total rows: {total}", file=sys.stderr)


if __name__ == "__main__":
    main()
