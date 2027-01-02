"""测试计划编排与批量执行：冻结用例/代码版本快照，顺序执行，失败自动建 BUG。"""
from __future__ import annotations
from django.db import transaction
from apps.testcases.models import TestCase
from .models import TestPlan, ExecutionRun, ExecutionResult
from .services import run_code_content, run_with_autofix, run_artifact_code, evidence_of

@transaction.atomic
def create_plan(project, name: str, testcase_ids: list[int]) -> TestPlan:
    cases = TestCase.objects.filter(project=project, id__in=testcase_ids)
    snapshot = {"cases": []}
    for case in cases:
        artifact = case.code_artifacts.first()
        snapshot["cases"].append({
            "testcase_id": case.id, "code": case.code,
            "testcase_version": case.current_version,
            "code_version": artifact.current_version if artifact else None,
        })
    return TestPlan.objects.create(project=project, name=name, snapshot=snapshot)

def run_plan(plan: TestPlan, base_url: str = "", user=None, matrix: dict | None = None) -> dict:
    from .flaky import flaky_case_ids
    from django.db import transaction
    from apps.projects.models import Project
    # Serialize scheduler admission with project soft deletion.
    with transaction.atomic():
        project=Project.objects.select_for_update().filter(pk=plan.project_id).first()
        if project is None:
            return {"run_id":None,"total":0,"passed":0,"failed":0,"skipped":0,"details":[],"cancelled":True}
        run = ExecutionRun.objects.create(plan=plan, status="running", environment="plan")
    flaky_ids = flaky_case_ids(project)  # 以本次计划执行之前的历史判定
    summary = {"run_id": run.id, "total": 0, "passed": 0, "failed": 0, "skipped": 0, "details": []}
    for item in plan.snapshot.get("cases", []):
        if not ExecutionRun.objects.filter(pk=run.pk,status="running").exists():
            summary["cancelled"]=True;return summary
        case = TestCase.objects.get(id=item["testcase_id"])
        artifact = case.code_artifacts.first()
        summary["total"] += 1
        if artifact is None:
            summary["skipped"] += 1
            reason = "未生成代码"
            if case.kind == "app":
                reason = ("App 用例请到用例详情使用「平台执行」运行（需要 platform_run 配置）；"
                          "测试计划只执行已生成代码的 API/UI 用例")
            summary["details"].append({"code": case.code, "status": "skipped", "reason": reason})
            continue
        current = artifact.versions.get(version_no=artifact.current_version)
        outcome = run_artifact_code(artifact, current.content, base_url=base_url, matrix=matrix)
        if not ExecutionRun.objects.filter(pk=run.pk,status="running").exists():
            summary["cancelled"]=True;return summary
        status = "skipped" if outcome.get("skipped") else ("passed" if outcome["passed"] else "failed")
        req_refs = [{"code": l.requirement.code, "version": l.requirement_version}
                    for l in case.requirement_links.select_related("requirement").all()]
        result = ExecutionResult.objects.create(
            run=run, testcase=case, testcase_version=case.current_version,
            code_version=artifact.current_version, requirement_refs=req_refs,
            status=status, evidence=evidence_of(outcome))
        summary[status] += 1
        detail = {"code": case.code, "status": status, "engine": outcome.get("engine", "pytest"),
                  "flaky": case.id in flaky_ids}
        projects: dict[str, str] = {}
        for t in outcome.get("tests") or []:
            name = t.get("project") or ""
            if not name:
                continue
            if t.get("status") == "failed":
                projects[name] = "failed"
            elif t.get("status") == "passed" and projects.get(name) != "failed":
                projects[name] = "passed"
            else:
                projects.setdefault(name, "skipped")
        if projects:
            detail["projects"] = projects
        if status == "failed" and case.id in flaky_ids:
            detail["flaky_note"] = "flaky 隔离：不自动建 BUG"
        if status == "failed":
            from . import attribution as attribution_mod
            att = attribution_mod.classify(outcome)
            result.attribution = att
            result.save(update_fields=["attribution"])
            detail["attribution"] = att
            if att.get("category") == "environment":
                detail["environment_note"] = "环境类失败，未自动建 BUG：" + att.get("reason", "")
        if status == "failed" and case.id not in flaky_ids and \
                (detail.get("attribution") or {}).get("category") != "environment":
            from apps.defects.services import create_defect_from_failure
            defect, created, fp = create_defect_from_failure(
                project=case.project, testcase=case, execution_result=result,
                title=f"用例 {case.code}《{case.title}》执行失败",
                description=outcome["output"][:2000], user=user)
            detail["defect"] = {"id": defect.id, "code": defect.code, "created": created}
        summary["details"].append(detail)
    if not ExecutionRun.objects.filter(pk=run.pk,status="running").update(status="finished"):
        summary["cancelled"]=True
    return summary
# ---------- 定时回归调度 ----------
from datetime import timedelta
from django.utils import timezone

def compute_next_run(plan, from_dt=None):
    """按计划配置算下一次运行时间（本地时区）。"""
    now = from_dt or timezone.now()
    if plan.schedule_type == "interval":
        return now + timedelta(hours=max(1, plan.interval_hours))
    try:
        hh, mm = (int(x) for x in plan.schedule_time.split(":"))
    except (ValueError, AttributeError):
        hh, mm = 2, 0
    candidate = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if candidate <= now:
        candidate += timedelta(days=1)
    return candidate

def plan_schedule_dict(plan) -> dict:
    return {
        "schedule_enabled": plan.schedule_enabled, "schedule_type": plan.schedule_type,
        "schedule_time": plan.schedule_time, "interval_hours": plan.interval_hours,
        "schedule_base_url": plan.schedule_base_url,
        "last_run_at": plan.last_run_at.isoformat() if plan.last_run_at else None,
        "next_run_at": plan.next_run_at.isoformat() if plan.next_run_at else None,
    }

def detect_missed_runs(now=None) -> list[dict]:
    """检测超过 2 倍调度周期仍未执行的漏跑计划，写入 AuditLog 告警。"""
    from apps.core.models import AuditLog
    now = now or timezone.now()
    missed = []
    qs = TestPlan.objects.filter(schedule_enabled=True, next_run_at__isnull=False)
    for plan in qs:
        interval_hours = max(1, plan.interval_hours) if plan.schedule_type == "interval" else 24
        threshold = now - timedelta(hours=2 * interval_hours)
        if plan.next_run_at < threshold:
            delay_seconds = int((now - plan.next_run_at).total_seconds())
            detail = {
                "plan_id": plan.id,
                "plan_name": plan.name,
                "project_id": plan.project_id,
                "expected_at": plan.next_run_at.isoformat(),
                "delay_seconds": delay_seconds,
                "interval_hours": interval_hours,
            }
            AuditLog.objects.create(
                action="missed_run",
                object_type="TestPlan",
                object_id=str(plan.id),
                detail=detail,
            )
            missed.append(detail)
    return missed


def run_due_plans(now=None) -> list[dict]:
    """执行所有到期的定时计划（供管理命令/调度脚本周期调用）。"""
    now = now or timezone.now()
    ran = []
    for plan in TestPlan.objects.filter(schedule_enabled=True, next_run_at__lte=now):
        summary = run_plan(plan, base_url=plan.schedule_base_url)
        if not summary.get("run_id") or summary.get("cancelled"):
            continue
        plan.last_run_at = now
        plan.next_run_at = compute_next_run(plan, from_dt=now)
        plan.save(update_fields=["last_run_at", "next_run_at"])
        ran.append({"plan_id": plan.id, "run_id": summary["run_id"], "total": summary["total"]})
    return ran
