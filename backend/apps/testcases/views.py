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
