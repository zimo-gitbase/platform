from django.shortcuts import get_object_or_404
from django.views.decorators.csrf import csrf_exempt
from apps.core.api import ok, fail, parse_body, current_operator
from apps.projects.models import Project
from apps.testcases.models import TestCase
from .models import TestPlan, ExecutionRun, ExecutionResult
from . import services

@csrf_exempt
def run_testcase_view(request, case_id: int):
    """执行一条用例的当前代码版本；失败自动建 BUG 并挂钩（免审批）。"""
    case = get_object_or_404(TestCase, id=case_id)
    data = parse_body(request)
    artifact = case.code_artifacts.first()
    if artifact is None:
        return fail("该用例尚未生成代码，请先一键生成代码", status=409)
    current = artifact.versions.get(version_no=artifact.current_version)
    operator = current_operator(request)
    plan, _ = TestPlan.objects.get_or_create(project=case.project, name="即时执行",
                                             defaults={"snapshot": {}})
    from .flaky import flaky_case_ids
    is_flaky = case.id in flaky_case_ids(case.project)  # 以本次执行之前的历史判定
    run = ExecutionRun.objects.create(plan=plan, status="running",
                                      environment=data.get("environment", "test"))
    outcome = services.run_artifact_code(artifact, current.content, base_url=data.get("base_url", ""))
    req_refs = [{"code": l.requirement.code, "version": l.requirement_version}
                for l in case.requirement_links.select_related("requirement").all()]
    result = ExecutionResult.objects.create(
        run=run, testcase=case, testcase_version=case.current_version,
        code_version=artifact.current_version, requirement_refs=req_refs,
        status="skipped" if outcome.get("skipped") else ("passed" if outcome["passed"] else "failed"),
        evidence=services.evidence_of(outcome))
    run.status = "finished"
    run.save(update_fields=["status"])
    payload = {"result_id": result.id, "status": result.status,
               "testcase_version": case.current_version, "code_version": artifact.current_version,
               "engine": outcome.get("engine", "pytest"), "flaky": is_flaky,
               "requirement_refs": req_refs, "auto_provisioned": bool(outcome.get("auto_provisioned"))}
    if result.status == "failed" and is_flaky:
        payload["flaky_note"] = "该用例历史结果存在翻转（flaky），本次失败已隔离：不自动建 BUG，结果照实记录"
    if result.status == "failed" and not is_flaky:
        from apps.defects.services import create_defect_from_failure
        defect, created, fp = create_defect_from_failure(
            project=case.project, testcase=case, execution_result=result,
            title=f"用例 {case.code}《{case.title}》执行失败",
            description=outcome["output"][:2000], user=operator)
        payload["defect"] = {"id": defect.id, "code": defect.code, "created": created, "fingerprint": fp}
    return ok(payload)


def result_trace_view(request, result_id: int):
    """下载某条执行结果的 Playwright trace（仅 TS 执行的结果有）；
    用 https://trace.playwright.dev 打开即可回放整段执行。"""
    from django.http import HttpResponse
    result = get_object_or_404(ExecutionResult, id=result_id)
    job_id = (result.evidence or {}).get("runner_job_id", "")
    if not job_id:
        return fail("该执行结果没有 trace 产物（仅 TS 执行生成）", status=404)
    from . import ts_client
    blob = ts_client.fetch_trace(job_id)
    if blob is None:
        return fail("trace 产物已不可用（执行服务未配置或任务已清理）", status=404)
    resp = HttpResponse(blob, content_type="application/zip")
    resp["Content-Disposition"] = f'attachment; filename="trace-result-{result_id}.zip"'
    return resp


def project_report_view(request, project_id: int):
    from apps.projects.models import Project
    from .reports import build_project_report
    project = get_object_or_404(Project, id=project_id)
    return ok(build_project_report(project))


@csrf_exempt
def create_plan_view(request, project_id: int):
    project = get_object_or_404(Project, id=project_id)
    data = parse_body(request)
    if request.method == "GET":
        from .plans import plan_schedule_dict
        rows = [{"id": pl.id, "name": pl.name, "snapshot": pl.snapshot, **plan_schedule_dict(pl)}
                for pl in project.test_plans.all().order_by("-id")]
        return ok({"plans": rows})
    if not data.get("name") or not data.get("testcase_ids"):
        return fail("name 与 testcase_ids 必填")
    from .plans import create_plan
    plan = create_plan(project, data["name"], [int(i) for i in data["testcase_ids"]])
    return ok({"plan_id": plan.id, "snapshot": plan.snapshot}, status=201)

MATRIX_BROWSERS = {"chromium", "firefox", "webkit"}
MATRIX_DEVICES = {"iPhone 14", "iPhone 15", "Pixel 7", "Pixel 8", "iPad Pro 11"}


@csrf_exempt
def run_plan_view(request, plan_id: int):
    plan = get_object_or_404(TestPlan, id=plan_id)
    data = parse_body(request)
    browsers = [b for b in (data.get("browsers") or []) if b in MATRIX_BROWSERS]
    devices = [d for d in (data.get("devices") or []) if d in MATRIX_DEVICES]
    matrix = {"browsers": browsers, "devices": devices} if (browsers or devices) else None
    from .plans import run_plan
    summary = run_plan(plan, base_url=data.get("base_url", ""), user=current_operator(request),
                       matrix=matrix)
    return ok(summary)
@csrf_exempt
def set_plan_schedule_view(request, plan_id: int):
    plan = get_object_or_404(TestPlan, id=plan_id)
    data = parse_body(request)
    from .plans import compute_next_run, plan_schedule_dict
    plan.schedule_enabled = bool(data.get("enabled"))
    plan.schedule_type = data.get("type") or plan.schedule_type
    plan.schedule_time = data.get("time") or plan.schedule_time
    plan.interval_hours = int(data.get("interval_hours") or plan.interval_hours)
    plan.schedule_base_url = data.get("base_url", plan.schedule_base_url)
    plan.next_run_at = compute_next_run(plan) if plan.schedule_enabled else None
    plan.save()
    return ok({"plan_id": plan.id, **plan_schedule_dict(plan)})
