"""发布判断：把缺陷、执行、覆盖、安全、数据断言汇成可解释的结论。"""
from __future__ import annotations

from django.utils import timezone

from datetime import timedelta


def decide(project, *, use_llm: bool = False, persist: bool = True, source: str = "") -> dict:
    from apps.defects.models import Defect
    from apps.executions.models import ExecutionResult
    from apps.traceability.models import RequirementCaseLink
    from apps.requirements_mgmt.models import Requirement
    from apps.secscan.models import SecurityRun

    since = timezone.now() - timedelta(days=7)
    evidence = []
    defects = Defect.objects.filter(project=project)
    open_defects = defects.exclude(status__in=["closed", "verified"])
    open_rows = list(open_defects.values_list("severity", "code")[:500])
    by_sev = {}
    for severity, _code in open_rows:
        by_sev[severity] = by_sev.get(severity, 0) + 1
    if by_sev:
        evidence.append({"type": "defects", "detail": by_sev,
                         "refs": [code for _sev, code in open_rows[:10]]})

    results = ExecutionResult.objects.filter(testcase__project=project, created_at__gte=since)
    failed = results.filter(status__in=("failed", "error"))
    from django.db.models import Count, Q
    agg = results.aggregate(total=Count("id"),
                            failed=Count("id", filter=Q(status__in=("failed", "error"))))
    data_failures = 0
    failed_evidence = list(failed.values_list("evidence", flat=True)[:500])
    for ev in failed_evidence:
        checks = (ev or {}).get("data_checks") or []
        if any(not c.get("passed") for c in checks):
            data_failures += 1
    if agg["total"]:
        evidence.append({"type": "executions", "detail": {
            "total": agg["total"], "failed": agg["failed"],
            "pass_rate": round((agg["total"] - agg["failed"]) / agg["total"], 3),
            "data_check_failures": data_failures},
            "refs": list(failed.values_list("testcase__code", flat=True)[:10])})

    total_reqs = Requirement.objects.filter(project=project).count()
    covered = RequirementCaseLink.objects.filter(requirement__project=project).values("requirement_id").distinct().count()
    if total_reqs:
        evidence.append({"type": "coverage", "detail": {
            "requirements": total_reqs, "covered": covered,
            "rate": round(covered / total_reqs, 4)}})

    from apps.testcases.models import TestCase
    untested_platforms = [(code, tags) for code, tags in
                          TestCase.objects.filter(project=project).values_list("code", "tags")
                          if "平台未适配" in (tags or [])]
    if untested_platforms:
        evidence.append({"type": "platform_gaps",
                         "detail": {"cases": len(untested_platforms),
                                    "platforms": sorted({t.split(":", 1)[1]
                                                         for _code, tags in untested_platforms
                                                         for t in (tags or [])
                                                         if t.startswith("platform:")})},
                         "refs": [code for code, _tags in untested_platforms[:10]]})

    sec = SecurityRun.objects.filter(project=project).order_by("-id").first()
    if sec:
        highs = [f for f in (sec.findings or []) if f.get("severity") == "high"]
        evidence.append({"type": "security", "detail": {"engine": sec.engine, "high": len(highs)},
                         "refs": [f.get("title", "")[:80] for f in highs[:5]]})

    verdict, reasons = "go", []
    if by_sev.get("critical"):
        verdict = "block"; reasons.append(f"存在 {by_sev['critical']} 个 critical 未关闭缺陷")
    if data_failures:
        verdict = "block" if verdict != "go" else "review"
        reasons.append(f"{data_failures} 条执行的数据库断言未通过")
    if by_sev.get("major", 0) >= 3:
        verdict = "block" if verdict == "block" else "review"
        reasons.append(f"major 未关闭缺陷 {by_sev['major']} 个（≥3）")
    if results.exists() and failed.count() > 0:
        verdict = verdict if verdict == "block" else "review"
        reasons.append(f"近 7 天有 {failed.count()} 次执行失败")
    if sec and any(f.get("severity") == "high" for f in (sec.findings or [])):
        verdict = verdict if verdict == "block" else "review"
        reasons.append("最近安全扫描存在高危")
    if untested_platforms:
        verdict = verdict if verdict == "block" else "review"
        reasons.append(f"{len(untested_platforms)} 条用例属于未适配平台，未执行（不能当作通过）")
    if not reasons:
        reasons.append("近 7 天无失败、无 critical/major 缺陷、无高危安全问题")

    summary = ""
    source = "rule"
    if use_llm:
        from apps.core import llm
        if llm.configured():
            data = llm.chat_json(
                '你是测试负责人。基于证据给出发布建议 JSON：{"summary":"不超过120字，必须引用证据中的数字/编号",'
                '"risks":["..."]}。只依据证据，不臆造。',
                f"项目：{project.name}\n判定：{verdict}\n理由：{'；'.join(reasons)}\n证据：" +
                __import__("json").dumps(evidence, ensure_ascii=False), timeout=120)
            if isinstance(data, dict) and data.get("summary"):
                summary = str(data["summary"])[:300]
                source = "llm"

    model = ""
    if use_llm and source == "llm":
        try:
            from apps.core import llm as _llm
            model = _llm.resolve_model() or ""
        except Exception:
            model = ""
    decision = {"verdict": verdict, "reasons": reasons, "summary": summary,
                "evidence": evidence, "source": source, "model": model}
    if persist:
        from .models import ReleaseDecision
        ReleaseDecision.objects.create(project=project, verdict=verdict, reasons=reasons,
                                       evidence=evidence, summary=summary,
                                       source=source or ("llm" if use_llm and summary else "rule"))
    return decision
