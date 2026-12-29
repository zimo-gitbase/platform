from django.shortcuts import get_object_or_404
from django.views.decorators.csrf import csrf_exempt
from apps.core.api import ok, fail, parse_body, current_operator
from apps.core.pagination import paginate
from apps.projects.models import Project
from apps.requirements_mgmt.models import Requirement
from apps.traceability.services import trace_for_testcase
from .models import TestCase, TestDataBatch, ExploratoryRun
from . import services

@csrf_exempt
def create_testcase_view(request, project_id: int):
    project = get_object_or_404(Project, id=project_id)
    if request.method == "GET":
        # 分页：?limit=&offset=（默认 50 条，与未分页时的既有断言兼容）；
        # select_related/prefetch_related 消除序列化时的关联查询 N+1。
        from django.db.models import F, Prefetch
        from apps.codegen.models import CodeVersion
        current_code = CodeVersion.objects.filter(version_no=F("artifact__current_version")).only(
            "artifact_id", "version_no", "based_on_testcase_version")
        qs = (project.testcases
              .select_related("maintainer", "iteration")
              .prefetch_related("requirement_links__requirement", "code_artifacts",
                                Prefetch("code_artifacts__versions", queryset=current_code, to_attr="guide_versions"))
              .order_by("code"))
        page = paginate(qs, request)
        page_rows = page["rows"]
        case_ids = [c.id for c in page_rows]
        last_results = {}
        if case_ids:
            from apps.executions.models import ExecutionResult
            for res in (ExecutionResult.objects
                        .filter(testcase_id__in=case_ids)
                        .order_by("testcase_id", "-id")
                        .values("testcase_id", "status", "created_at", "testcase_version",
                                "code_version", "requirement_refs")):
                last_results.setdefault(res["testcase_id"], res)
        rows = []
        for c in page_rows:
            req_codes = sorted({lnk.requirement.code for lnk in c.requirement_links.all() if lnk.requirement_id})
            lr = last_results.get(c.id)
            artifacts = list(c.code_artifacts.all())
            # The test plan chooses the first artifact by primary key. An old
            # script or a prior run must not be presented as current readiness.
            artifact = min(artifacts, key=lambda a: a.pk) if artifacts else None
            script_state = "missing"
            if artifact:
                current = next((v for v in artifact.guide_versions if v.version_no == artifact.current_version), None)
                script_state = ("ready" if current and artifact.status == "fresh"
                                and current.based_on_testcase_version == c.current_version
                                and artifact.kind == c.kind else "review")
            expected_refs = {(link.requirement.code, link.requirement_version)
                             for link in c.requirement_links.all()
                             if link.requirement.status == "active"
                             and link.requirement.project_id == project.pk
                             and link.requirement_version == link.requirement.current_version
                             and link.testcase_version == c.current_version}
            refs = lr.get("requirement_refs") if lr else []
            actual_refs = {(r["code"], r["version"]) for r in refs
                           if isinstance(r, dict) and isinstance(r.get("code"), str)
                           and isinstance(r.get("version"), int)} if isinstance(refs, list) else set()
            current_status = ""
            # Historical results do not record artifact ID. If several scripts
            # could share a version number, do not infer which one was run.
            if (lr and script_state == "ready" and len(artifacts) == 1
                    and lr["testcase_version"] == c.current_version
                    and lr["code_version"] == artifact.current_version
                    and expected_refs.issubset(actual_refs)):
                current_status = lr["status"]
            rows.append({
                "id": c.id,
                "code": c.code,
                "title": c.title,
                "kind": c.kind,
                "module": c.module or "", "module_id": c.module_node_id,
                "priority": c.priority,
                "origin": c.origin,
                "tags": c.tags or [],
                "current_version": c.current_version,
                "status": c.status,
                "maintainer": c.maintainer.username if c.maintainer else "",
                "iteration": c.iteration.name if c.iteration else "",
                "requirement_codes": req_codes,
                "has_code": bool(artifacts),
                "last_status": lr["status"] if lr else "",
                "current_script_state": script_state,
                "current_run_status": current_status,
                "last_run_at": lr["created_at"].isoformat() if lr and lr.get("created_at") else "",
                "updated_at": c.updated_at.isoformat() if c.updated_at else "",
            })
        return ok({"testcases": rows, "total": page["total"], "limit": page["limit"],
                   "offset": page["offset"], "has_more": page["has_more"]})
    operator = current_operator(request)
    data = parse_body(request)
    if not data.get("title"):
        return fail("title 必填")
    requirement = None
    if data.get("requirement_id"):
        requirement = get_object_or_404(Requirement, id=data["requirement_id"], project=project)
    case = services.create_testcase(project, data["title"], kind=data.get("kind", "api"), user=operator,
                                    steps=data.get("steps", []), preconditions=data.get("preconditions", ""),
                                    requirement=requirement, module=data.get("module", ""))
    return ok({"id": case.id, "code": case.code, "module": case.module, "version": case.current_version}, status=201)

def testcase_detail(request, case_id: int):
    case = get_object_or_404(TestCase, id=case_id)
    return ok(trace_for_testcase(case))
# ---------- 测试数据工厂 ----------
@csrf_exempt
def generate_testdata_view(request, project_id: int):
    project = get_object_or_404(Project, id=project_id)
    if request.method == "GET":
        rows = [{"id": b.id, "kind": b.kind, "run_id": b.run_id, "count": b.count,
                 "created_at": b.created_at.isoformat()}
                for b in project.testdata_batches.all().order_by("-id")]
        return ok({"batches": rows})
    data = parse_body(request)
    from . import datafactory
    try:
        records = datafactory.make_records(data.get("kind", "user"),
                                           min(int(data.get("count", 10)), 500))
    except ValueError as exc:
        return fail(str(exc))
    batch = TestDataBatch.objects.create(
        project=project, kind=data.get("kind", "user"),
        run_id=data.get("run_id") or datafactory.new_run_id(),
        count=len(records), records=records, created_by=current_operator(request))
    return ok({"id": batch.id, "run_id": batch.run_id, "count": batch.count,
               "records": records}, status=201)

def testdata_batch_detail(request, batch_id: int):
    batch = get_object_or_404(TestDataBatch, id=batch_id)
    return ok({"id": batch.id, "kind": batch.kind, "run_id": batch.run_id,
               "count": batch.count, "records": batch.records})

@csrf_exempt
def cleanup_testdata_view(request, project_id: int):
    """按 run 标记或批次清理造数（执行后清理策略）。"""
    project = get_object_or_404(Project, id=project_id)
    data = parse_body(request)
    qs = project.testdata_batches.all()
    if data.get("run_id"):
        qs = qs.filter(run_id=data["run_id"])
    elif data.get("batch_id"):
        qs = qs.filter(id=data["batch_id"])
    else:
        return fail("run_id 或 batch_id 必填")
    deleted, _ = qs.delete()
    return ok({"deleted_batches": deleted})


@csrf_exempt
def review_case_view(request, case_id: int):
    """用例评审：approve/reject/needs_review，记录评审人与备注。"""
    case = get_object_or_404(TestCase, id=case_id)
    if request.method != "POST":
        return fail("仅支持 POST", status=405)
    data = parse_body(request)
    from apps.projects.loop import review_case
    try:
        review_case(case, data.get("action", ""), data.get("note", ""), current_operator(request))
    except ValueError as exc:
        return fail(str(exc), status=400)
    from apps.core.audit import log_audit
    log_audit(current_operator(request), "testcase.review", "testcase", case.id,
              {"project_id": case.project_id, "action": data.get("action")})
    return ok({"id": case.id, "status": case.status})


@csrf_exempt
def coverage_jobs_view(request, project_id: int):
    """POST：启动「未覆盖需求补齐用例」任务；GET：列出该项目最近任务。"""
    from apps.projects.models import Project
    from . import coverage
    from .models import CoverageJob
    project = get_object_or_404(Project, id=project_id)
    if request.method == "GET":
        jobs = CoverageJob.objects.filter(project=project)[:20]
        return ok({"jobs": [coverage.serialize(j) for j in jobs]})
    data = parse_body(request)
    job = coverage.start_job(project, mode=data.get("mode", "rule"),
                             per_requirement=data.get("per_requirement", 1),
                             ai_limit=data.get("ai_limit", 0),
                             only_uncovered=bool(data.get("only_uncovered", True)),
                             target=data.get("target", ""),
                             user=current_operator(request))
    from apps.core.audit import log_audit
    log_audit(current_operator(request), "project.coverage_backfill", "coverage_job", job.id,
              {"project_id": project.id, "mode": job.mode, "per_requirement": job.per_requirement})
    return ok(coverage.serialize(job), status=201)


def coverage_job_detail(request, job_id: int):
    from . import coverage
    from .models import CoverageJob
    job = get_object_or_404(CoverageJob, id=job_id)
    return ok(coverage.serialize(job))


@csrf_exempt
def coverage_job_cancel(request, job_id: int):
    from . import coverage
    from .models import CoverageJob
    if request.method != "POST":
        return fail("仅支持 POST", status=405)
    job = get_object_or_404(CoverageJob, id=job_id)
    coverage.cancel_job(job)
    return ok(coverage.serialize(job))
# ---------- 自动断言生成 ----------
@csrf_exempt
def assertions_generate_view(request, project_id: int):
    """从 schema + 需求生成数据断言候选（不落库，先给用户挑）。"""
    if request.method != "POST":
        return fail("仅支持 POST", status=405)
    project = get_object_or_404(Project, id=project_id)
    data = parse_body(request)
    case = requirement = None
    if data.get("case_id"):
        case = get_object_or_404(TestCase, id=data["case_id"], project=project)
    if data.get("requirement_id"):
        requirement = get_object_or_404(Requirement, id=data["requirement_id"], project=project)
    from apps.projects import assertions
    try:
        out = assertions.generate(project, case=case, requirement=requirement,
                                  use_llm=bool(data.get("use_llm", True)))
    except Exception as exc:
        return fail(f"断言生成失败：{exc}", status=500)
    return ok(out)


@csrf_exempt
def assertions_apply_view(request, case_id: int):
    """把选中的断言写入用例新版本（data_checks），保留版本审计。"""
    if request.method != "POST":
        return fail("仅支持 POST", status=405)
    case = get_object_or_404(TestCase, id=case_id)
    data = parse_body(request)
    rows = data.get("assertions")
    if not isinstance(rows, list) or not rows:
        return fail("assertions 必填（数组）")
    if not case.versions.filter(version_no=case.current_version).exists():
        return fail("用例缺少当前版本，无法写入断言；请先保存一次用例版本", status=400)
    db_rows = [r for r in rows if isinstance(r, dict) and r.get("kind") == "db" and r.get("sql")]
    if not db_rows:
        return fail("没有可写入的数据库断言（需要 kind=db 且带 sql）", status=400)
    from apps.projects import assertions
    try:
        out = assertions.apply_to_case(case, rows, user=current_operator(request))
    except Exception as exc:
        return fail(f"断言写入失败：{exc}", status=500)
    return ok(out)


@csrf_exempt
def assertions_run_view(request, case_id: int):
    """立即执行用例当前版本的数据断言（只读），形成执行记录与证据。"""
    if request.method != "POST":
        return fail("仅支持 POST", status=405)
    case = get_object_or_404(TestCase, id=case_id)
    version = case.versions.filter(version_no=case.current_version).first()
    checks = ((version.test_data or {}).get("data_checks") if version else None) or []
    runnable = [c for c in checks if isinstance(c, dict) and c.get("sql")]
    if not runnable:
        return fail("当前用例没有可执行的数据断言（sql）；先自动生成并应用", status=409)
    from apps.executions.dbcheck import run_checks, dsn_for
    if not dsn_for(case.project):
        return fail("未配置被测数据库（项目 db_url 或知识库 db_path），无法执行数据断言；"
                    "这是环境配置问题，不会记为用例失败", status=409)
    try:
        results = run_checks(case.project, runnable)
    except Exception as exc:
        return fail(f"数据断言执行失败：{exc}", status=500)
    from apps.executions.models import ExecutionRun, ExecutionResult, TestPlan
    if not TestCase.objects.filter(pk=case.pk).exists():
        return fail("项目已删除或执行已终止",status=409)
    plan, _ = TestPlan.objects.get_or_create(project=case.project, name="数据断言",
                                             defaults={"snapshot": {}})
    run = ExecutionRun.objects.create(plan=plan, status="running", environment="test")
    failed = [r for r in results if not r.get("passed")]
    result = ExecutionResult.objects.create(
        run=run, testcase=case, testcase_version=case.current_version,
        requirement_refs=[{"code": l.requirement.code, "version": l.requirement_version}
                          for l in case.requirement_links.select_related("requirement").all()],
        status="failed" if failed else "passed",
        evidence={"data_checks": results},
        attribution={"category": "data", "confidence": 0.85,
                     "reason": f"{len(failed)} 条数据断言未通过",
                     "action": "检查写入/事务/幂等逻辑，修复后重跑"} if failed else {})
    if not ExecutionRun.objects.filter(pk=run.pk,status="running").update(status="finished"):
        return fail("执行已终止",status=409)
    payload = {"result_id": result.id, "status": result.status,
               "checks": results, "failed": len(failed)}
    if failed:
        from apps.defects.services import create_defect_from_failure
        defect, created, _ = create_defect_from_failure(
            project=case.project, testcase=case, execution_result=result,
            title=f"用例 {case.code}《{case.title}》数据断言未通过",
            description="; ".join(f"{c.get('table')} {c.get('assert')}: {c.get('error') or '有违规数据'}"
                                  for c in failed)[:2000],
            user=current_operator(request))
        payload["defect"] = {"code": defect.code, "created": created}
    return ok(payload)


# ---------- 探索式测试 ----------
def _exploratory_plan(project, data: dict):
    from . import exploratory
    strategy = str(data.get("strategy") or "mixed")
    max_cases = int(data.get("max_cases") or 40)
    if data.get("case_id"):
        case = get_object_or_404(TestCase, id=data["case_id"], project=project)
        return case, exploratory.plan_for_case(case, strategy=strategy, max_cases=max_cases)
    if data.get("api_id"):
        api = get_object_or_404(project.discovered_apis, id=data["api_id"])
        return api, exploratory.plan_for_api(api, strategy=strategy, max_cases=max_cases)
    raise ValueError("需要 api_id 或 case_id")


@csrf_exempt
def exploratory_plan_view(request, project_id: int):
    """预览探索式场景（不执行）：变异/缺失/pairwise 会生成哪些请求。"""
    if request.method != "POST":
        return fail("仅支持 POST", status=405)
    project = get_object_or_404(Project, id=project_id)
    try:
        target, plan = _exploratory_plan(project, parse_body(request))
    except ValueError as exc:
        return fail(str(exc), status=400)
    return ok(plan)


@csrf_exempt
def exploratory_run_view(request, project_id: int):
    """执行探索式场景：真实发请求，5xx/超时建 BUG，非法输入被 2xx 接受标可疑。"""
    project = get_object_or_404(Project, id=project_id)
    if request.method == "GET":
        rows = [{"id": r.id, "target": r.target, "base_url": r.base_url, "strategy": r.strategy,
                 "status": r.status, "scenario_count": r.scenario_count,
                 "summary": r.summary, "created_at": r.created_at.isoformat()}
                for r in project.exploratory_runs.all()[:30]]
        return ok({"runs": rows})
    if request.method != "POST":
        return fail("仅支持 POST/GET", status=405)
    data = parse_body(request)
    base_url = str(data.get("base_url") or "").strip()
    if not base_url:
        return fail("base_url 必填（探索式测试必须打到真实服务）")
    try:
        target, plan = _exploratory_plan(project, data)
    except ValueError as exc:
        return fail(str(exc), status=400)
    from . import exploratory
    outcome = exploratory.execute_plan(project, base_url, plan.get("scenarios") or [],
                                       user=current_operator(request))
    if not outcome.get("allowed", True):
        return fail(outcome.get("error", "目标不被允许"), status=403)
    run = ExploratoryRun.objects.create(
        project=project, base_url=base_url, strategy=plan.get("strategy", "mixed"),
        target=plan.get("api", ""), status="finished",
        scenario_count=outcome.get("total", 0),
        summary={k: outcome.get(k) for k in ("total", "counts", "duration_ms")},
        results=outcome.get("results") or [], created_by=current_operator(request))
    defects = exploratory.create_crash_defects(project, outcome.get("findings") or [],
                                               user=current_operator(request))
    return ok({"run_id": run.id, "target": plan.get("api"), "total": outcome.get("total"),
               "counts": outcome.get("counts"), "duration_ms": outcome.get("duration_ms"),
               "findings": outcome.get("findings"), "defects": defects,
               "results": [r for r in (outcome.get("results") or [])[:60]]})


@csrf_exempt
def exploratory_run_detail(request, run_id: int):
    run = get_object_or_404(ExploratoryRun, id=run_id)
    return ok({"id": run.id, "target": run.target, "base_url": run.base_url,
               "strategy": run.strategy, "status": run.status,
               "scenario_count": run.scenario_count, "summary": run.summary,
               "results": run.results, "created_at": run.created_at.isoformat()})
