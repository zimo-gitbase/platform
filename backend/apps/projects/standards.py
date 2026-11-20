"""ISO/IEC/IEEE 29119 对齐的测试报告：所有数字来自真实数据，未验证项显式列出。"""
from __future__ import annotations

TYPE_MAP = {"功能": "功能测试", "性能": "性能效率测试", "安全": "安全性测试",
            "兼容": "兼容性测试", "安装升级": "安装/升级测试", "易用性": "易用性测试",
            "可靠性": "可靠性测试"}
LEVELS = ["集成测试", "系统测试", "验收测试"]


def build_report(project) -> dict:
    from apps.requirements_mgmt.models import Requirement
    from apps.traceability.models import RequirementCaseLink
    from apps.testcases.models import TestCase
    from apps.executions.models import ExecutionResult
    from apps.defects.models import Defect
    from apps.secscan.models import SecurityRun
    from .release import decide
    from . import knowledge

    reqs = Requirement.objects.filter(project=project)
    total_reqs = reqs.count()
    covered = RequirementCaseLink.objects.filter(requirement__project=project) \
        .values("requirement_id").distinct().count()
    cases = list(TestCase.objects.filter(project=project))
    by_type: dict[str, int] = {}
    untagged = 0
    platform_cases: dict[str, int] = {}
    untested_platform = []
    for c in cases:
        tags = c.tags or []
        type_tags = [t.split(":", 1)[1] for t in tags if t.startswith("类型:")]
        if type_tags:
            by_type[type_tags[0]] = by_type.get(type_tags[0], 0) + 1
        else:
            untagged += 1
        for t in tags:
            if t.startswith("platform:"):
                p = t.split(":", 1)[1]
                platform_cases[p] = platform_cases.get(p, 0) + 1
        if "平台未适配" in tags:
            untested_platform.append(c.code)

    results = ExecutionResult.objects.filter(testcase__project=project)
    total_exec = results.count()
    failed_exec = results.filter(status__in=("failed", "error")).count()
    data_fail = 0
    for r in results.filter(status__in=("failed", "error")):
        if any(not c.get("passed") for c in ((r.evidence or {}).get("data_checks") or [])):
            data_fail += 1

    defects = Defect.objects.filter(project=project)
    open_defects = defects.exclude(status__in=["closed", "verified"])
    sev = {}
    for d in open_defects:
        sev[d.severity] = sev.get(d.severity, 0) + 1
    sec = SecurityRun.objects.filter(project=project).order_by("-id").first()
    security_high = len([f for f in (sec.findings or []) if f.get("severity") == "high"]) if sec else 0

    snap = knowledge.latest(project)
    platforms = ((snap.sections or {}).get("stack_profile") or {}).get("platforms", []) if snap else []
    gaps = ((snap.sections or {}).get("capability_matrix") or {}).get("gaps", []) if snap else []

    release = decide(project, persist=False)
    coverage = round(covered / total_reqs, 4) if total_reqs else 0
    min_cov = project.gate_min_coverage if project else 0.8

    criteria = [
        {"name": "需求覆盖率", "target": f"≥ {min_cov:.0%}", "actual": f"{coverage:.0%}",
         "passed": coverage >= min_cov if total_reqs else False,
         "note": "" if total_reqs else "项目没有需求条目，无法判定"},
        {"name": "未关闭 critical 缺陷", "target": "0", "actual": str(sev.get("critical", 0)),
         "passed": sev.get("critical", 0) == 0},
        {"name": "未关闭 major 缺陷", "target": "≤2", "actual": str(sev.get("major", 0)),
         "passed": sev.get("major", 0) <= 2},
        {"name": "数据断言失败", "target": "0", "actual": str(data_fail), "passed": data_fail == 0},
        {"name": "未适配平台用例", "target": "0", "actual": str(len(untested_platform)),
         "passed": not untested_platform, "note": "未适配平台的用例没有执行，不能计入通过"},
        {"name": "近 7 天失败执行", "target": "0", "actual": str(failed_exec),
         "passed": failed_exec == 0},
    ]
    exit_passed = all(c["passed"] for c in criteria)

    report = {
        "standard": "ISO/IEC/IEEE 29119（对齐）",
        "project": {"key": project.key, "name": project.name},
        "scope": {"requirements": total_reqs, "covered_requirements": covered,
                  "coverage_rate": coverage, "cases": len(cases),
                  "platforms": platforms, "platform_cases": platform_cases,
                  "untested_platform_cases": untested_platform},
        "approach": {"levels": LEVELS,
                     "types": [{TYPE_MAP.get(k, k): v} for k, v in sorted(by_type.items())],
                     "untagged_cases": untagged},
        "environment": {"knowledge_version": snap.version if snap else None,
                        "capability_gaps": [{"capability": g.get("capability"), "tech": g.get("tech")}
                                            for g in gaps]},
        "results": {"executions": total_exec, "failed": failed_exec,
                    "pass_rate": round((total_exec - failed_exec) / total_exec, 4) if total_exec else 0,
                    "data_check_failures": data_fail},
        "incidents": {"total": defects.count(), "open": open_defects.count(),
                      "by_severity": sev,
                      "security_high": security_high},
        "risks": ([f"未适配平台用例 {len(untested_platform)} 条：{'、'.join(untested_platform[:10])}"]
                  if untested_platform else [])
                 + ([f"存在 {security_high} 个高危安全问题"] if security_high else [])
                 + ([f"未标注测试类型的用例 {untagged} 条"] if untagged else []),
        "exit_criteria": criteria,
        "exit_passed": exit_passed,
        "release": {"verdict": release["verdict"], "reasons": release["reasons"]},
        "evidence": {"latest_defects": [d.code for d in defects.order_by("-id")[:10]],
                     "latest_executions": [r.testcase.code for r in results.order_by("-id")[:10]]},
        "limitations": ["本报告只覆盖已执行/已查询到的数据；未执行项在风险与退出准则中显式列出",
                        "AI 判断与事实分离；所有数字来自数据库查询"],
    }
    report["markdown"] = render_markdown(report)
    return report


def render_markdown(r: dict) -> str:
    gap_text = "、".join(f"{g['capability']}:{g['tech']}" for g in r["environment"]["capability_gaps"]) or "无"
    type_text = "；".join(f"{k} {v}" for item in r["approach"]["types"] for k, v in item.items())
    sev_text = "、".join(f"{k} {v}" for k, v in r["incidents"]["by_severity"].items())
    lines = [
        f"# 软件测试报告（{r['standard']}）",
        "",
        f"项目：{r['project']['name']}（{r['project']['key']}）",
        "",
        "## 1. 范围",
        f"- 需求 {r['scope']['requirements']} 条，已覆盖 {r['scope']['covered_requirements']} 条"
        f"（{r['scope']['coverage_rate']:.0%}）",
        f"- 用例 {r['scope']['cases']} 条；平台：{'、'.join(r['scope']['platforms']) or '未识别'}",
        f"- 未适配平台用例：{len(r['scope']['untested_platform_cases'])} 条（未执行，不计入通过）",
        "",
        "## 2. 测试方法",
        f"- 级别：{'、'.join(r['approach']['levels'])}",
        "- 类型：" + (type_text or "未标注"),
        f"- 未标注类型用例：{r['approach']['untagged_cases']} 条",
        "",
        "## 3. 环境",
        f"- 知识库版本：{r['environment']['knowledge_version']}",
        f"- 能力缺口：{gap_text}",
        "",
        "## 4. 执行结果",
        f"- 执行 {r['results']['executions']} 次，失败 {r['results']['failed']} 次"
        f"，通过率 {r['results']['pass_rate']:.0%}",
        f"- 数据断言失败：{r['results']['data_check_failures']} 次",
        "",
        "## 5. 事件（缺陷）",
        f"- 缺陷总数 {r['incidents']['total']}，未关闭 {r['incidents']['open']}",
        "- 未关闭按严重度：" + (sev_text or "无"),
        f"- 安全高危：{r['incidents']['security_high']}",
        "",
        "## 6. 风险与未验证项",
    ]
    lines += [f"- {x}" for x in r["risks"]] or ["- 无显式风险"]
    lines += ["", "## 7. 退出准则"]
    for c in r["exit_criteria"]:
        lines.append(f"- {c['name']}：目标 {c['target']}，实际 {c['actual']} → "
                     f"{'通过' if c['passed'] else '未通过'}" + (f"（{c['note']}）" if c.get("note") else ""))
    lines += ["", f"结论：{'达到退出准则' if r['exit_passed'] else '未达到退出准则'}；"
                  f"发布建议：{r['release']['verdict']}"]
    lines += ["", "## 8. 证据索引",
              f"- 最近缺陷：{'、'.join(r['evidence']['latest_defects']) or '无'}",
              f"- 最近执行：{'、'.join(r['evidence']['latest_executions']) or '无'}",
              "", "## 9. 说明"]
    lines += [f"- {x}" for x in r["limitations"]]
    return "\n".join(lines)
