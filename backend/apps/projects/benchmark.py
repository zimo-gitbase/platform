"""效果基准：历史缺陷的"可检测性"评估（代理指标，明确口径）。

真实召回需要把缺陷对应的故障重新注入被测系统再跑用例；平台不修改业务代码，
因此这里用可审计的代理口径：
- 关联召回：缺陷是否挂了用例（溯源链是否成立）；
- 断言召回：关联用例是否有可执行断言（数据断言/接口断言/代码断言）；
- 可复现：关联用例是否有代码产物、是否真正执行过；
- 平台自发现：缺陷是否由平台执行/扫描自动创建（按 Defect.source 结构化分组）。

输出按缺陷来源分组 + 缺口样本，用于指导补用例/补断言/补链路，不冒充真实故障注入。
"""
from __future__ import annotations

import re

# Defect.source -> 展示用中文标签；未知来源原值展示
SOURCE_LABELS = {
    "execution": "执行失败",
    "fuzz": "接口 Fuzz",
    "exploratory": "探索式",
    "security": "安全扫描",
    "perf": "性能检查",
    "taskcheck": "任务检查",
    "manual": "手工/导入",
}
DEFAULT_SOURCE = "manual"

# legacy 兜底：source 缺失/为 manual 时才用标题一次性推断（兼容历史数据与外部导入）
LEGACY_TITLE_PATTERNS = [
    ("执行失败", re.compile(r"^用例 .*执行失败$")),
    ("接口 Fuzz", re.compile(r"^\[接口Fuzz\]")),
    ("探索式", re.compile(r"^\[探索式\]")),
    ("安全扫描", re.compile(r"^\[安全\]")),
    ("性能检查", re.compile(r"^\[性能\]")),
    ("契约/接口", re.compile(r"^\[(契约|接口)\]")),
    ("数据一致性", re.compile(r"^\[(数据|并发|幂等)\]")),
]


def _label_for(source: str) -> str:
    raw = (source or "").strip()
    return SOURCE_LABELS.get(raw.lower(), raw)


def _legacy_group_of(title: str, external_id: str = "") -> str:
    for name, pattern in LEGACY_TITLE_PATTERNS:
        if pattern.match(title or ""):
            return name
    return "外部导入" if external_id else ""


def _group_of(defect) -> str:
    """优先按 Defect.source 结构化分组；source 缺失或 manual 时才回退标题推断。"""
    raw = (getattr(defect, "source", "") or "").strip()
    if raw and raw.lower() != DEFAULT_SOURCE:
        return _label_for(raw)
    legacy = _legacy_group_of(getattr(defect, "title", "") or "",
                              getattr(defect, "external_id", "") or "")
    if legacy:
        return legacy
    return _label_for(DEFAULT_SOURCE)


def _case_has_assertion(case) -> bool:
    version = case.versions.filter(version_no=case.current_version).first()
    data = (version.test_data or {}) if version else {}
    if (data.get("data_checks") or []) or (data.get("api_assertions") or []):
        return True
    artifact = case.code_artifacts.first()
    if artifact is None:
        return False
    current = artifact.versions.filter(version_no=artifact.current_version).first()
    content = (current.content or "") if current else ""
    return bool(re.search(r"\bassert\b|\bexpect\(", content))


def historical_defect_recall(project) -> dict:
    from apps.defects.models import Defect
    from apps.executions.models import ExecutionResult

    defects = list(project.defects.prefetch_related("case_links__testcase").all())
    groups: dict[str, dict] = {}
    rows = []
    for defect in defects:
        g = _group_of(defect)
        stat = groups.setdefault(g, {"total": 0, "with_case": 0, "assertion_backed": 0,
                                     "executed": 0, "has_artifact": 0})
        stat["total"] += 1
        cases = [link.testcase for link in defect.case_links.all()]
        with_case = bool(cases)
        assertion = any(_case_has_assertion(c) for c in cases) if cases else False
        has_artifact = any(c.code_artifacts.exists() for c in cases) if cases else False
        executed = False
        if cases:
            executed = ExecutionResult.objects.filter(testcase_id__in=[c.id for c in cases]).exists()
        stat["with_case"] += int(with_case)
        stat["assertion_backed"] += int(assertion)
        stat["executed"] += int(executed)
        stat["has_artifact"] += int(has_artifact)
        rows.append({"id": defect.id, "code": defect.code, "title": defect.title, "severity": defect.severity,
                     "status": defect.status, "group": g, "cases": [c.code for c in cases],
                     "with_case": with_case, "assertion_backed": assertion,
                     "has_artifact": has_artifact, "executed": executed})

    total = len(rows)
    with_case = sum(1 for r in rows if r["with_case"])
    assertion = sum(1 for r in rows if r["assertion_backed"])
    executed = sum(1 for r in rows if r["executed"])
    proxy = sum(1 for r in rows if r["with_case"] and r["assertion_backed"])
    for stat in groups.values():
        stat["proxy_detected"] = stat["assertion_backed"]
        stat["proxy_recall"] = round(stat["assertion_backed"] / stat["total"] * 100, 1) if stat["total"] else 0
    gaps = [r for r in rows if not r["with_case"] or not r["assertion_backed"]]
    from .benchmarks import calculate_recall_rate
    real_recall = calculate_recall_rate(project)
    return {
        "definition": (
            "代理口径：关联召回=缺陷挂了用例；断言召回=关联用例有可执行断言；"
            "可复现=用例有代码产物且执行过。真实召回需故障注入，平台不改业务代码，"
            "因此本页用于量化'链路+断言'覆盖，不作为故障注入结论。"
        ),
        "summary": {
            "total": total,
            "with_case": with_case,
            "assertion_backed": assertion,
            "executed": executed,
            "proxy_detected": proxy,
            "link_rate": round(with_case / total * 100, 1) if total else 0,
            "assertion_rate": round(assertion / total * 100, 1) if total else 0,
            "proxy_recall": round(proxy / total * 100, 1) if total else 0,
            "real_reproduced": real_recall["reproduced_defects"],
            "real_recall_rate": real_recall["recall_rate"],
        },
        "real_recall": real_recall,
        "groups": [{"group": g, **stat} for g, stat in sorted(
            groups.items(), key=lambda kv: kv[1]["total"], reverse=True)],
        "gaps": gaps[:30],
        "gap_total": len(gaps),
        "rows": rows,
    }
