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


def build_test_plan(project) -> dict:
    """ISO/IEC/IEEE 29119-3 风格的测试计划（内容来自真实数据，缺口显式列出）。"""
    from apps.requirements_mgmt.models import Requirement
    from apps.testcases.models import TestCase
    from apps.executions.models import ExecutionResult, TestLevelRun
    from . import knowledge, risk as risk_mod, release

    snap = knowledge.latest(project)
    sec = (snap.sections or {}) if snap else {}
    reqs = Requirement.objects.filter(project=project)
    cases = list(TestCase.objects.filter(project=project))
    execs = ExecutionResult.objects.filter(testcase__project=project)
    iters = list(project.iterations.all()[:10])
    plans = list(project.test_plans.all()[:10])
    level_runs = {}
    for r in TestLevelRun.objects.filter(project=project,
                                         level__in=("unit", "integration")).order_by("id"):
        level_runs[r.level] = r  # 同级别多次导入取最新一次
    unit_run, integ_run = level_runs.get("unit"), level_runs.get("integration")
    stack = sec.get("stack_profile") or {}
    matrix = sec.get("capability_matrix") or {}
    try:
        risks = risk_mod.ranking(project, limit=8).get("rows") or []
    except Exception:
        risks = []
    try:
        verdict = release.decide(project, persist=False)
    except Exception:
        verdict = {}

    def _junit_evidence(run) -> str:
        return f"导入 {run.total} 条 JUnit，通过 {run.passed}/失败 {run.failed}"

    levels = [
        {"level": "单元测试", "covered": bool(unit_run),
         "evidence": _junit_evidence(unit_run) if unit_run
         else "平台不执行 SUT 自身单测（缺口，见未完成任务 #6）",
         "approach": "开发侧产出 JUnit 报告，平台导入并统计（只消费，不执行）" if unit_run
         else "由开发侧负责；平台只消费其报告（未接入）"},
        {"level": "集成测试", "covered": bool(integ_run),
         "evidence": _junit_evidence(integ_run) if integ_run
         else "通过接口/协议适配间接覆盖；无独立集成测试编排",
         "approach": "接口链路 + JUnit 报告导入统计" if integ_run
         else "接口链路 + DB/队列检查（部分）"},
        {"level": "系统测试", "covered": True,
         "evidence": f"用例 {len(cases)} 条；执行 {execs.count()} 次；接口/UI/桌面/移动平台执行",
         "approach": "用例设计 → 代码执行 → 数据/日志断言 → 归因/建单"},
        {"level": "验收测试", "covered": True,
         "evidence": f"验收标准来自需求；发布门禁 {'已启用' if project.gate_enabled else '未启用'}",
         "approach": "风险排序 + 覆盖率 + 缺陷阻断 + 发布判断"},
    ]
    envs = [{"platform": p, "adapter": "已接入" if p in ("web", "api") else "见能力矩阵"}
            for p in (stack.get("platforms") or [])]
    entry = [
        "需求已入库并挂接用例（追溯链可查）",
        "被测环境可访问；执行所需驱动/服务已就绪（否则 409，不伪造）",
        "数据库 DSN 已配置（数据断言需要；缺省不执行）",
        "用例与代码版本已冻结（计划快照）",
    ]
    exit_criteria = [
        f"需求覆盖率 ≥ {int(project.gate_min_coverage * 100)}%（门禁阈值）",
        "阻断级缺陷清零；失败用例有归因",
        "数据断言与日志断言无未解释失败",
        f"发布判断结论为 go（当前：{verdict.get('verdict', '未计算')}）",
    ]
    plan = {
        "standard": "ISO/IEC/IEEE 29119-3（测试计划）",
        "project": {"id": project.id, "name": project.name, "key": project.key},
        "scope": {
            "requirements": reqs.count(),
            "testcases": len(cases),
            "executions": execs.count(),
            "platforms": stack.get("platforms") or [],
            "capabilities": matrix.get("summary") or {},
        },
        "references": ["项目创建概念图纸 v1.2", "README（PRD）", "项目知识库快照"],
        "levels": levels,
        "environments": envs,
        "schedule": [{"iteration": i.name, "status": i.status,
                      "start": str(i.start_date or ""), "end": str(i.end_date or "")} for i in iters],
        "plans": [{"id": p.id, "name": p.name,
                   "next_run": p.next_run_at.isoformat() if p.next_run_at else "",
                   "schedule_enabled": p.schedule_enabled} for p in plans],
        "entry_criteria": entry,
        "exit_criteria": exit_criteria,
        "roles": [{"role": "Owner", "user": project.owner.username if project.owner else ""},
                  {"role": "测试执行", "user": "平台自动化"}],
        "deliverables": ["测试计划（本文件）", "执行证据（截图/日志/响应）", "缺陷单",
                         "ISO 29119 测试报告", "发布判断"],
        "risks": [{"requirement": r.get("code") or r.get("requirement"), "score": r.get("score"),
                   "reasons": (r.get("reasons") or [])[:3]} for r in risks],
        "limitations": (["单元/集成级测试未覆盖（缺口）"] if not (unit_run and integ_run)
                        else ["单元/集成级来自开发侧导入的 JUnit 报告，平台未自行执行该级别用例"])
                       + ["移动/桌面真机未实测时，相关计划项标记为待验证"],
    }
    plan["markdown"] = render_test_plan(plan)
    return plan


def render_test_plan(plan: dict) -> str:
    p = plan["project"]
    lines = [f"# 测试计划 · {p['name']}（{p['key']}）", "",
             f"> {plan['standard']}　生成于真实项目数据；缺口已显式标注。", "",
             "## 1. 范围", "",
             f"- 需求：{plan['scope']['requirements']} 条；用例：{plan['scope']['testcases']} 条；"
             f"执行：{plan['scope']['executions']} 次",
             f"- 平台：{', '.join(plan['scope']['platforms']) or '未识别'}", "",
             "## 2. 测试级别", "", "| 级别 | 覆盖 | 依据 |", "|---|---|---|"]
    for lv in plan["levels"]:
        lines.append(f"| {lv['level']} | {'是' if lv['covered'] else '否（缺口）'} | {lv['evidence']} |")
    lines += ["", "## 3. 环境", ""]
    for env in plan["environments"]:
        lines.append(f"- {env['platform']}：{env['adapter']}")
    lines += ["", "## 4. 进度", ""]
    for s in plan["schedule"]:
        lines.append(f"- {s['iteration']}（{s['status']}）{s['start']} → {s['end']}")
    for p2 in plan["plans"]:
        lines.append(f"- 计划 {p2['name']}：下次 {p2['next_run'] or '未排期'}；定时{'开' if p2['schedule_enabled'] else '关'}")
    lines += ["", "## 5. 入口准则", ""]
    lines += [f"- {x}" for x in plan["entry_criteria"]]
    lines += ["", "## 6. 出口准则", ""]
    lines += [f"- {x}" for x in plan["exit_criteria"]]
    lines += ["", "## 7. 交付物", ""]
    lines += [f"- {x}" for x in plan["deliverables"]]
    lines += ["", "## 8. 风险（前 8）", ""]
    for r in plan["risks"]:
        lines.append(f"- {r['requirement']}：{r['score']}（{'；'.join(r['reasons']) or '—'}）")
    lines += ["", "## 9. 局限", ""]
    lines += [f"- {x}" for x in plan["limitations"]]
    return "\n".join(lines)


def process_audit(project) -> dict:
    """ISO 29119 过程审计：按过程条款核对平台实际证据，缺就写缺。"""
    from apps.testcases.models import CaseReview, TestCase
    from apps.executions.models import ExecutionResult, TestLevelRun
    from apps.defects.models import Defect
    from .standards import build_report
    from . import knowledge

    snap = knowledge.latest(project)
    report = build_report(project)
    cases = TestCase.objects.filter(project=project).count()
    execs = ExecutionResult.objects.filter(testcase__project=project).count()
    defects = Defect.objects.filter(project=project).count()
    reviews = CaseReview.objects.filter(case__project=project).count()
    level_runs = {}
    for r in TestLevelRun.objects.filter(project=project,
                                         level__in=("unit", "integration")).order_by("id"):
        level_runs[r.level] = r
    if level_runs:
        labels = {"unit": "单元", "integration": "集成"}
        level_evidence = "；单元/集成测试级别：已导入 JUnit（" + "、".join(
            f"{labels[k]} {v.total} 条，通过 {v.passed}/失败 {v.failed}"
            for k, v in level_runs.items()) + "）"
    else:
        level_evidence = "；单元/集成测试级别：未导入 JUnit 报告（缺口）"
    checks = [
        ("组织级测试过程", "测试方针与目标", "supported",
         "概念图纸 v1.2 定义目标/硬约束/验收；门禁可配置"),
        ("测试管理过程", "测试计划", "supported" if snap else "missing",
         "自动生成 ISO 29119-3 测试计划（含入口/出口准则）" if snap else "未构建知识库，无法生成计划"),
        ("测试管理过程", "监控与控制", "supported" if execs else "partial",
         f"执行 {execs} 次；调度器心跳/门禁/趋势可查" if execs else "尚未执行，监控无数据"),
        ("测试管理过程", "风险与决策", "supported" if report.get("risks") else "partial",
         "风险排序 + 发布判断 + 门禁"),
        ("动态测试过程", "测试设计与实现", "supported" if cases else "missing",
         f"用例 {cases} 条；自动断言/探索式/高阶场景" if cases else "无用例"),
        ("动态测试过程", "测试环境", "partial",
         "环境页可检测/指南；真实设备与 broker 未全部实测（未完成任务 1/2）"),
        ("动态测试过程", "测试执行",
         "supported" if execs else ("partial" if level_runs else "missing"),
         (f"{execs} 次执行，证据可回查" if execs else "未执行") + level_evidence),
        ("动态测试过程", "事件（缺陷）管理", "partial" if defects else "missing",
         f"{defects} 条缺陷；自动建单/去重/归因，外部系统同步未做（#18）"),
        ("测试报告过程", "报告与沟通", "supported",
         "ISO 29119 报告（JSON/Markdown）可下载"),
        ("测试结束过程", "结束与归档", "partial",
         "报告/证据保留；备份与恢复演练未做（#16）"),
        ("过程改进", "评审与反哺", "partial" if reviews else "missing",
         f"评审 {reviews} 次；AI 质量趋势有，但无正式过程审计记录" if reviews else "无用例评审记录"),
    ]
    rows = [{"clause": c, "item": i, "status": s, "evidence": e} for c, i, s, e in checks]
    summary = {k: sum(1 for r in rows if r["status"] == k) for k in ("supported", "partial", "missing")}
    summary["total"] = len(rows)
    return {"standard": "ISO/IEC/IEEE 29119（过程审计）", "rows": rows,
            "summary": summary,
            "note": "状态来自平台真实数据；partial/missing 即缺口，不粉饰。"}
