"""Flaky 检测与隔离（静态域方案 C）：用已有执行历史识别不稳定用例。

定义（Google 口径）：同一用例、同一用例版本、同一代码版本、相同执行目标和矩阵下，
既出现过 passed 又出现过 failed，即结果发生「翻转」——不是产品回归也不是稳定通过。
治理红线：只打标与隔离（失败时不自动建 BUG、不拦计划），绝不自动把失败改判为通过；
隔离不是删除，用例仍照常执行、结果照实记录。
"""
from __future__ import annotations
from collections import defaultdict
import hashlib
import json
from urllib.parse import urlsplit
from .models import ExecutionResult


def execution_scope(base_url, matrix=None):
    """Fingerprint the target and matrix without storing URL credentials or query strings."""
    try:
        url = urlsplit(base_url or "")
        target = [url.scheme, url.hostname, url.port, url.path.rstrip("/"), matrix or {}]
        return hashlib.sha256(json.dumps(target, sort_keys=True).encode()).hexdigest()[:20]
    except (ValueError, TypeError):
        return "invalid"


def flaky_versions(project, scope):
    return {(e["testcase_id"], g["testcase_version"], g["code_version"])
            for e in compute_flaky(project) for g in e["groups"] if g["scope"] in (None, scope)}


def compute_flaky(project) -> list[dict]:
    """返回项目内被判定 flaky 的用例列表（含翻转证据）。"""
    groups: dict[tuple, dict] = defaultdict(lambda: {"passed": 0, "failed": 0})
    case_info: dict[int, dict] = {}
    qs = (ExecutionResult.objects.filter(run__plan__project=project)
          .exclude(status="skipped").select_related("testcase"))
    for r in qs:
        key = (r.testcase_id, r.testcase_version, r.code_version, (r.evidence or {}).get("execution_scope"))
        if r.status in ("passed", "failed"):
            groups[key][r.status] += 1
        case_info[r.testcase_id] = {"code": r.testcase.code, "title": r.testcase.title}
    flaky: dict[int, dict] = {}
    for (case_id, tc_ver, code_ver, scope), counts in groups.items():
        if counts["passed"] and counts["failed"]:
            total = counts["passed"] + counts["failed"]
            entry = flaky.setdefault(case_id, {
                "testcase_id": case_id, **case_info[case_id],
                "groups": [], "passed": 0, "failed": 0})
            entry["groups"].append({"scope": scope, "testcase_version": tc_ver, "code_version": code_ver,
                                    "passed": counts["passed"], "failed": counts["failed"]})
            entry["passed"] += counts["passed"]
            entry["failed"] += counts["failed"]
    for entry in flaky.values():
        total = entry["passed"] + entry["failed"]
        entry["flip_rate"] = round(min(entry["passed"], entry["failed"]) / total, 4) if total else 0
    return sorted(flaky.values(), key=lambda e: -e["flip_rate"])


def flaky_case_ids(project) -> set[int]:
    return {e["testcase_id"] for e in compute_flaky(project)}
