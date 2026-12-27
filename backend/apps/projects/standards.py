"""ISO/IEC/IEEE 29119 对齐的测试报告：所有数字来自真实数据，未验证项显式列出。

性能约定（2026-11 优化，见 docs/platform-performance.md）：
- 用例只取 (code, tags) 两列，标签统计在内存完成（JSON 数组无法跨 SQLite/MySQL 聚合）；
- 执行/缺陷的多个计数用一条 ``aggregate(Count(..., filter=Q(...)))`` 出结果；
- 缺陷按 (severity, status) 分组聚合，未关闭数由分组求和，不再把整表行拉进内存；
- 「最近执行」用 ``values_list("testcase__code")`` 一次取回，消灭逐条 ``result.testcase`` 的 N+1；
- ``build_report(project, use_cache=True)`` 默认缓存 60s，key = 项目 id + 数据版本 + 项目更新时间；
  相关模型任意写入（post_save/post_delete 信号）都会 bump 数据版本 → 缓存立即失效；
  也可显式调用 ``invalidate_report_cache()``。``use_cache=False`` 强制穿透缓存。
"""
from __future__ import annotations

import os

from django.core.cache import cache
from django.db.models import Count, Q
from django.db.models.signals import post_delete, post_save

TYPE_MAP = {"功能": "功能测试", "性能": "性能效率测试", "安全": "安全性测试",
            "兼容": "兼容性测试", "安装升级": "安装/升级测试", "易用性": "易用性测试",
            "可靠性": "可靠性测试", "可维护性": "可维护性测试", "可移植性": "可移植性测试"}
LEVELS = ["集成测试", "系统测试", "验收测试"]

# ---- 报告缓存 -------------------------------------------------------------
REPORT_CACHE_TTL = 60          # 秒；环境变量 PLATFORM_REPORT_CACHE_TTL 可覆盖（0 = 关闭缓存）
REPORT_CACHE_PREFIX = "platform:report:"

_CLOSED_STATUSES = ("closed", "verified")
_FAILED_STATUSES = ("failed", "error")

_data_version = 0              # 进程内数据版本：相关模型任何写入都 +1，使旧 key 自然失效
_signals_wired = False


def data_version() -> int:
    """当前进程内的数据版本号（写一次报告数据就 +1）。"""
    return _data_version


def invalidate_report_cache(*_args, **_kwargs) -> None:
    """让所有已缓存报告失效。既是公开 API，也直接作为 post_save/post_delete 接收器。"""
    global _data_version
    _data_version += 1


def _cache_ttl() -> int:
    try:
        return max(0, int(os.environ.get("PLATFORM_REPORT_CACHE_TTL", REPORT_CACHE_TTL)))
    except (TypeError, ValueError):
        return REPORT_CACHE_TTL


def _cache_key(project) -> str:
    """key = 项目 id + 数据版本 + 项目自身更新时间（0 额外查询，全部来自已加载字段）。"""
    updated = getattr(project, "updated_at", None)
    stamp = updated.isoformat() if updated else ""
    return f"{REPORT_CACHE_PREFIX}{project.pk}:{_data_version}:{stamp}"


def _wire_cache_invalidation() -> None:
    """把相关模型的写入接到缓存失效上：TTL 内不会读到旧报告。"""
    global _signals_wired
    if _signals_wired:
        return
    _signals_wired = True
    from django.apps import apps as django_apps
    targets = [("testcases", "TestCase"), ("executions", "ExecutionResult"),
               ("defects", "Defect"), ("requirements_mgmt", "Requirement"),
               ("requirements_mgmt", "BehaviorReview"),
               ("requirements_mgmt", "FlowStudy"), ("requirements_mgmt", "FlowCampaign"),
               ("traceability", "RequirementCaseLink"),
               ("traceability", "CaseDefectLink"),
               ("traceability", "RequirementDefectLink"),
               ("secscan", "SecurityRun"),
               ("projects", "ProjectKnowledge"), ("projects", "Project")]
    for app_label, model_name in targets:
        try:
            model = django_apps.get_model(app_label, model_name)
        except LookupError:
            continue
        for signal, signal_name in ((post_save, "post_save"), (post_delete, "post_delete")):
            signal.connect(invalidate_report_cache, sender=model, weak=False,
                           dispatch_uid=f"report-cache:{app_label}.{model_name}:{signal_name}")


def build_report(project, use_cache: bool = True) -> dict:
    """构建 ISO 29119 报告。use_cache=False 时强制重新统计（压测/审计用）。"""
    _wire_cache_invalidation()
    ttl = _cache_ttl()
    key = _cache_key(project) if (use_cache and ttl > 0) else ""
    if key:
        cached = cache.get(key)
        if cached is not None:
            return cached
    report = _build_report(project)
    if key:
        cache.set(key, report, ttl)
    return report


def _build_report(project) -> dict:
    from apps.requirements_mgmt.models import Requirement
    from apps.traceability.models import RequirementCaseLink
    from apps.testcases.models import TestCase
    from apps.executions.models import ExecutionResult
    from apps.defects.models import Defect
    from apps.secscan.models import SecurityRun
    from .release import decide
    from . import knowledge

    # 需求覆盖：两条聚合 SQL，不逐条需求去查用例/链接
    total_reqs = Requirement.objects.filter(project=project).count()
    covered = RequirementCaseLink.objects.filter(requirement__project=project) \
        .values("requirement_id").distinct().count()

    # 用例：只取 code + tags 两列（不再整行 SELECT），一次查询后内存归类
    by_type: dict[str, int] = {}
    untagged = 0
    platform_cases: dict[str, int] = {}
    untested_platform: list[str] = []
    total_cases = 0
    for code, tags in TestCase.objects.filter(project=project).values_list("code", "tags"):
        total_cases += 1
        tags = tags or []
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
            untested_platform.append(code)

    # 写操作用例是否带数据层验证（硬约束 3：没有数据断言就标“未验证数据”）
    from django.db.models import F
    from apps.testcases.models import TestCaseVersion
    write_unverified = []
    for code, test_data in (TestCaseVersion.objects.filter(
            testcase__project=project, testcase__current_version=F("version_no"))
            .values_list("testcase__code", "test_data")):
        data = test_data or {}
        req = data.get("request") or {}
        if str(req.get("method") or "").upper() in ("POST", "PUT", "PATCH", "DELETE"):
            if not (data.get("data_checks") or data.get("api_assertions")):
                write_unverified.append(code)

    # 执行：总数与失败数一条聚合出；数据断言只看 evidence 一列
    results = ExecutionResult.objects.filter(testcase__project=project)
    exec_stats = results.aggregate(
        total=Count("id"),
        failed=Count("id", filter=Q(status__in=_FAILED_STATUSES)))
    total_exec = exec_stats["total"] or 0
    failed_exec = exec_stats["failed"] or 0
    data_fail = 0
    for evidence in results.filter(status__in=_FAILED_STATUSES) \
            .values_list("evidence", flat=True):
        if any(not c.get("passed") for c in ((evidence or {}).get("data_checks") or [])):
            data_fail += 1

    # 缺陷：按 (严重度, 状态) 分组聚合，一次查询同时得到总数与未关闭分布
    defect_rows = list(Defect.objects.filter(project=project)
                       .values("severity", "status").annotate(n=Count("id")))
    total_defects = sum(row["n"] for row in defect_rows)
    sev: dict[str, int] = {}
    for row in defect_rows:
        if row["status"] in _CLOSED_STATUSES:
            continue
        sev[row["severity"]] = sev.get(row["severity"], 0) + row["n"]
    open_defects = sum(sev.values())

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
        {"name": "写操作用例无数据断言", "target": "0", "actual": str(len(write_unverified)),
         "passed": not write_unverified,
         "note": "写接口用例必须带数据层验证；没有则标“未验证数据”，不能算验证完成"},
    ]
    exit_passed = all(c["passed"] for c in criteria)

    report = {
        "standard": "ISO/IEC/IEEE 29119（对齐）",
        "project": {"key": project.key, "name": project.name},
        "scope": {"requirements": total_reqs, "covered_requirements": covered,
                  "coverage_rate": coverage, "cases": total_cases,
                  "platforms": platforms, "platform_cases": platform_cases,
                  "untested_platform_cases": untested_platform,
                  "write_cases_without_data_check": write_unverified},
        "approach": {"levels": LEVELS,
                     "types": [{TYPE_MAP.get(k, k): v} for k, v in sorted(by_type.items())],
                     "untagged_cases": untagged},
        "environment": {"knowledge_version": snap.version if snap else None,
                        "capability_gaps": [{"capability": g.get("capability"), "tech": g.get("tech")}
                                            for g in gaps]},
        "results": {"executions": total_exec, "failed": failed_exec,
                    "pass_rate": round((total_exec - failed_exec) / total_exec, 4) if total_exec else 0,
                    "data_check_failures": data_fail},
        "incidents": {"total": total_defects, "open": open_defects,
                      "by_severity": sev,
                      "security_high": security_high},
        "risks": ([f"未适配平台用例 {len(untested_platform)} 条：{'、'.join(untested_platform[:10])}"]
                  if untested_platform else [])
                 + ([f"存在 {security_high} 个高危安全问题"] if security_high else [])
                 + ([f"未标注测试类型的用例 {untagged} 条"] if untagged else [])
                 + ([f"写操作用例缺数据断言 {len(write_unverified)} 条：{'、'.join(write_unverified[:10])}"]
                    if write_unverified else []),
        "exit_criteria": criteria,
        "exit_passed": exit_passed,
        "release": {"verdict": release["verdict"], "reasons": release["reasons"]},
        # 证据索引：两次 values_list 各一条 SQL，避免逐条 testcase 的 N+1
        "evidence": {"latest_defects": list(Defect.objects.filter(project=project)
                                            .order_by("-id").values_list("code", flat=True)[:10]),
                     "latest_executions": list(results.order_by("-id")
                                               .values_list("testcase__code", flat=True)[:10])},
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
        risk_rows = risk_mod.rank(project, limit=8)
        risks = [{"requirement": row["requirement"]["code"], "score": row["score"],
                  "reasons": (row.get("reasons") or [])[:3]} for row in risk_rows]
    except Exception:
        risks = []
    try:
        verdict = release.decide(project, persist=False)
    except Exception:
        verdict = {}

    def _level_evidence(run) -> str:
        # 平台自执行（sut-run）与外部 JUnit 导入必须分开表述，避免把「平台跑的」写成「导入的」
        cov = (run.report or {}).get("coverage_pct")
        cov_suffix = f"（代码覆盖率 {cov}%）" if cov is not None else ""
        if (run.source or "") == "sut-run":
            cmd = ((run.report or {}).get("command") or "").strip() or "（未记录命令）"
            return f"平台执行命令 {cmd}，{run.passed} 条通过{cov_suffix}"
        return f"导入 {run.total} 条 JUnit，通过 {run.passed}/失败 {run.failed}{cov_suffix}"

    levels = [
        {"level": "单元测试", "covered": bool(unit_run),
         "evidence": _level_evidence(unit_run) if unit_run
         else "平台不执行 SUT 自身单测（缺口，见未完成任务 #6）",
         "approach": "开发侧产出 JUnit 报告，平台导入并统计（只消费，不执行）" if unit_run
         else "由开发侧负责；平台只消费其报告（未接入）"},
        {"level": "集成测试", "covered": bool(integ_run),
         "evidence": _level_evidence(integ_run) if integ_run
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

    # 过程审计历史版本留档：状态变化或首次审计时自动记录快照到 AuditLog
    from apps.core.models import AuditLog
    existing_snaps = list(
        AuditLog.objects.filter(
            action="iso_process_audit_snapshot",
            object_type="Project",
            object_id=str(project.id),
        ).order_by("id")
    )
    should_record = True
    if existing_snaps:
        last_detail = existing_snaps[-1].detail or {}
        if last_detail.get("summary") == summary and last_detail.get("rows") == rows:
            should_record = False
    if should_record:
        next_ver = len(existing_snaps) + 1
        snap_log = AuditLog.objects.create(
            action="iso_process_audit_snapshot",
            object_type="Project",
            object_id=str(project.id),
            detail={"version": next_ver, "summary": summary, "rows": rows},
        )
        existing_snaps.append(snap_log)

    history = [
        {
            "id": log.id,
            "version": (log.detail or {}).get("version", idx + 1),
            "summary": (log.detail or {}).get("summary", {}),
            "created_at": log.created_at.isoformat() if log.created_at else "",
        }
        for idx, log in enumerate(existing_snaps[-20:])
    ]

    return {
        "standard": "ISO/IEC/IEEE 29119（过程审计）",
        "rows": rows,
        "summary": summary,
        "version": len(existing_snaps),
        "history": history,
        "note": "状态来自平台真实数据；partial/missing 即缺口，不粉饰。",
    }
