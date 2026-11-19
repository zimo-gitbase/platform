from django.shortcuts import get_object_or_404
from django.views.decorators.csrf import csrf_exempt
from apps.core.api import ok, fail, parse_body, current_operator
from apps.projects.models import Project
from apps.requirements_mgmt.models import Requirement
from apps.traceability.services import trace_for_testcase
from .models import TestCase, TestDataBatch
from . import services

@csrf_exempt
def create_testcase_view(request, project_id: int):
    project = get_object_or_404(Project, id=project_id)
    if request.method == "GET":
        rows = [{"id": c.id, "code": c.code, "title": c.title, "kind": c.kind,
                 "current_version": c.current_version, "status": c.status}
                for c in project.testcases.all().order_by("code")]
        return ok({"testcases": rows})
    operator = current_operator(request)
    data = parse_body(request)
    if not data.get("title"):
        return fail("title 必填")
    requirement = None
    if data.get("requirement_id"):
        requirement = get_object_or_404(Requirement, id=data["requirement_id"], project=project)
    case = services.create_testcase(project, data["title"], kind=data.get("kind", "api"), user=operator,
                                    steps=data.get("steps", []), preconditions=data.get("preconditions", ""),
                                    requirement=requirement)
    return ok({"id": case.id, "code": case.code, "version": case.current_version}, status=201)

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
