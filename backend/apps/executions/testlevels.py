"""单元/集成级测试报告导入：安全解析 JUnit XML，落库 TestLevelRun，返回摘要。

安全约束：
- 只接受字符串输入，UTF-8 编码后 ≤ 5MB；
- 拒绝 DTD/ENTITY 声明（禁止外部实体与实体膨胀攻击）；
- 用 xml.etree.ElementTree 解析，不启用任何外部资源加载。

解析失败一律抛 ValueError，消息指明具体原因（供接口 400 直接透出）。
"""
from __future__ import annotations

import xml.etree.ElementTree as ET

MAX_XML_BYTES = 5 * 1024 * 1024
LEVELS = {
    "unit": "单元",
    "integration": "集成",
    "system": "系统",
    "acceptance": "验收",
    "maintainability": "可维护性",
    "portability": "可移植性",
}
MAX_REPORT_FAILURES = 200   # 报告里保留的失败明细上限，避免超大 XML 撑爆 JSONField
MAX_REPORT_CASES = 500      # 报告里保留的用例状态上限


def _local(tag) -> str:
    """标签本地名（兼容带命名空间的 JUnit 产物）。"""
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1]


def _as_int(value, default: int = 0) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def _as_ms(value) -> int:
    """JUnit 的 time 属性单位是秒（浮点），统一转毫秒整数。"""
    try:
        seconds = float(str(value).strip())
    except (TypeError, ValueError):
        return 0
    if seconds < 0:
        return 0
    return int(round(seconds * 1000))


def _reject_unsafe(xml_text: str) -> None:
    lowered = xml_text.lower()
    if "<!doctype" in lowered or "<!entity" in lowered:
        raise ValueError("JUnit XML 含 DTD/ENTITY 声明，已拒绝（禁止外部实体）")


def parse_junit(xml_text) -> dict:
    """解析 JUnit XML，统计 testcase 的 total/passed/failed/skipped/duration_ms。

    失败明细只保留前 200 条，用例状态只保留前 500 条（report 里注明是否截断）。
    """
    if not isinstance(xml_text, str) or not xml_text.strip():
        raise ValueError("JUnit XML 不能为空")
    raw = xml_text.encode("utf-8")
    if len(raw) > MAX_XML_BYTES:
        raise ValueError(f"JUnit XML 超过 5MB 上限（实际 {len(raw)} 字节）")
    _reject_unsafe(xml_text)
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise ValueError(f"JUnit XML 解析失败：{exc}") from exc
    if _local(root.tag) not in ("testsuites", "testsuite"):
        raise ValueError(f"不是 JUnit 报告：根元素为 <{_local(root.tag)}>，应为 <testsuites> 或 <testsuite>")

    total = passed = failed = skipped = duration_ms = 0
    failures: list[dict] = []
    cases: list[dict] = []
    suites: list[dict] = []
    cases_truncated = failures_truncated = False
    case_time_ms = 0

    for el in root.iter():
        kind = _local(el.tag)
        if kind == "testsuite":
            suites.append({"name": el.get("name") or "",
                           "tests": _as_int(el.get("tests")),
                           "failures": _as_int(el.get("failures")),
                           "errors": _as_int(el.get("errors")),
                           "skipped": _as_int(el.get("skipped")),
                           "time_ms": _as_ms(el.get("time"))})
            continue
        if kind != "testcase":
            continue

        total += 1
        name = el.get("name") or ""
        classname = el.get("classname") or el.get("class") or ""
        time_ms = _as_ms(el.get("time"))
        case_time_ms += time_ms
        detail = None
        is_failed = is_skipped = False
        for child in el:
            child_kind = _local(child.tag)
            if child_kind in ("failure", "error"):
                is_failed = True
                if detail is None:
                    detail = {"kind": child_kind,
                              "type": child.get("type") or "",
                              "message": (child.get("message") or "").strip()[:500]}
            elif child_kind == "skipped":
                is_skipped = True
        if is_failed:
            status = "failed"
            failed += 1
            if len(failures) < MAX_REPORT_FAILURES:
                failures.append({"name": name, "classname": classname, **(detail or {})})
            else:
                failures_truncated = True
        elif is_skipped:
            status = "skipped"
            skipped += 1
        else:
            status = "passed"
            passed += 1
        if len(cases) < MAX_REPORT_CASES:
            cases.append({"name": name, "classname": classname,
                          "status": status, "time_ms": time_ms})
        else:
            cases_truncated = True

    if total == 0:
        raise ValueError("JUnit XML 中未找到 <testcase>，无测试结果可导入")

    if case_time_ms:
        duration_ms = case_time_ms
    else:  # 只有套件级 time 时退化为套件耗时之和
        duration_ms = sum(s["time_ms"] for s in suites)

    report = {
        "source": "junit",
        "suites": suites[:50],
        "failures": failures,
        "cases": cases,
        "case_count": total,
        "cases_truncated": cases_truncated,
        "failures_truncated": failures_truncated,
        "suite_attributes": {k: _as_int(root.get(k)) for k in ("tests", "failures", "errors", "skipped")}
        if _local(root.tag) == "testsuite" else {},
    }
    return {"total": total, "passed": passed, "failed": failed, "skipped": skipped,
            "duration_ms": duration_ms, "report": report}


def import_report(project, level, xml, user=None, coverage_pct: float | None = None,
                  coverage_output: str | None = None) -> dict:
    """校验级别 → 解析 JUnit → 保存 TestLevelRun → 返回摘要。非法输入抛 ValueError。"""
    from .models import TestLevelRun
    from .suttests import parse_coverage_percentage

    if project is None:
        raise ValueError("缺少项目，无法导入测试级别报告")
    code = (level or "").strip() if isinstance(level, str) else ""
    if code not in LEVELS:
        raise ValueError(f"未知测试级别：{level!r}；可选 {'/'.join(LEVELS)}")
    summary = parse_junit(xml)
    resolved_cov = coverage_pct
    if resolved_cov is None and coverage_output:
        resolved_cov = parse_coverage_percentage(coverage_output)
    if resolved_cov is None:
        resolved_cov = parse_coverage_percentage(xml)
    if resolved_cov is not None:
        summary["report"]["coverage_pct"] = round(float(resolved_cov), 2)
    run = TestLevelRun.objects.create(
        project=project, level=code, source="junit",
        total=summary["total"], passed=summary["passed"], failed=summary["failed"],
        skipped=summary["skipped"], duration_ms=summary["duration_ms"],
        report=summary["report"],
        created_by=user if getattr(user, "pk", None) else None,
    )
    text = f"导入 {run.total} 条 JUnit，通过 {run.passed}/失败 {run.failed}"
    if run.skipped:
        text += f"/跳过 {run.skipped}"
    return {"run_id": run.id, "project": project.id, "level": code, "level_label": LEVELS[code],
            "source": run.source, "total": run.total, "passed": run.passed,
            "failed": run.failed, "skipped": run.skipped, "duration_ms": run.duration_ms,
            "coverage_pct": summary["report"].get("coverage_pct"),
            "summary": text}
