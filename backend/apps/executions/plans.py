"""测试计划编排与批量执行：冻结用例/代码版本快照，顺序执行，失败自动建 BUG。"""
from __future__ import annotations
from django.db import transaction
from apps.testcases.models import TestCase
from .models import TestPlan, ExecutionRun
from .services import run_artifact_code
from .evaluation import record_result

def pending_review(case):
    if case.status == "disabled":
        return "用例已停用"
    if case.status == "needs_review":
        return "用例变更后尚未复核"
    if case.status == "draft" and case.origin in ("rule", "llm"):
        return "自动生成的草稿尚未复核，不能用于正式验收"
    return ""


def requirement_refs(case, version):
    links = case.requirement_links.filter(testcase_version=version).select_related("requirement")
    return [{"id": link.requirement_id, "code": link.requirement.code, "version": link.requirement_version} for link in links]


@transaction.atomic
def create_plan(project, name: str, testcase_ids: list[int], *, journey=None) -> TestPlan:
    cases = TestCase.objects.filter(project=project, id__in=testcase_ids).in_bulk()
    if any(case_id not in cases for case_id in testcase_ids):
        raise ValueError("计划包含不存在或不属于本项目的用例")
    snapshot = {"cases": []}
    if journey is not None:
        snapshot["journey"] = journey
    for case_id in dict.fromkeys(testcase_ids):
        case = cases[case_id]
        artifact = case.code_artifacts.first()
        snapshot["cases"].append({
            "testcase_id": case.id, "code": case.code,
            "testcase_version": case.current_version, "blocked_reason": pending_review(case),
            "artifact_id": artifact.pk if artifact else None,
            "language": artifact.language if artifact else None,
            "code_version": artifact.current_version if artifact else None,
            "requirement_refs": requirement_refs(case, case.current_version),
        })
    return TestPlan.objects.create(project=project, name=name, snapshot=snapshot)


def _frozen_code(case, item):
    if item.get("blocked_reason"):
        return None, item["blocked_reason"]
    if item.get("code_version") is None:
        return None, "计划创建时未生成代码"
    artifacts = case.code_artifacts.all()
    if "artifact_id" in item:
        artifacts = artifacts.filter(pk=item["artifact_id"])
    elif artifacts.count() != 1:
        return None, "旧计划无法唯一定位原始代码工件"
    artifact = artifacts.first()
    version = artifact.versions.filter(version_no=item["code_version"]).first() if artifact else None
    if not version or version.based_on_testcase_version != item.get("testcase_version"):
        return None, "冻结的代码版本缺失或与用例版本不匹配"
    if "language" not in item and artifact.current_version != version.version_no:
        return None, "旧计划未保存执行语言，工件已改版，请重新建立可追溯的计划"
    return version, ""


def run_plan(plan: TestPlan, base_url: str = "", user=None, matrix: dict | None = None) -> dict:
    run = ExecutionRun.objects.create(plan=plan, status="running", environment="plan")
    try:
        summary = _execute_snapshot(plan, run, base_url, user, matrix)
    except Exception:
        run.status = "error"
        run.save(update_fields=["status"])
        raise
    run.status = "finished"
    run.save(update_fields=["status"])
    return summary


def _execute_snapshot(plan, run, base_url, user, matrix):
    from .flaky import execution_scope, flaky_versions
    scope = execution_scope(base_url, matrix)
    unstable = flaky_versions(plan.project, scope)
    batch = plan.snapshot.get("flow_study")
    if batch:
        from apps.flow_lab.services import run_frozen_plan
        versions, outcomes = run_frozen_plan(plan, base_url)
    summary = {"run_id": run.id, "total": 0, "passed": 0, "failed": 0, "skipped": 0, "details": []}
    for item in plan.snapshot.get("cases", []):
        summary["total"] += 1
        if batch:
            frozen = versions.get(item["testcase_id"])
            case = frozen.testcase if frozen else None
        else:
            case = TestCase.objects.filter(project=plan.project, pk=item["testcase_id"]).first()
        if case is None:
            summary["skipped"] += 1
            summary["details"].append({"code": item.get("code"), "status": "skipped", "reason": "找不到冻结的项目用例"})
            continue
        # Both lookup paths already constrain the case to this plan's project.
        case.project = plan.project
        case_version = item["testcase_version"]
        if batch:
            version, reason = frozen, ""
            outcome = outcomes[case.pk]
        else:
            from .reviewed_replay import binding, run_bound
            version, reason = _frozen_code(case, item)
            frozen = case.versions.filter(version_no=case_version).first()
            if version:
                language = item.get("language") or version.artifact.language
                bound = binding(case, frozen, version.content, journey_study=plan.snapshot.get("journey"),
                                plan_item=item)
                outcome = run_bound(case, bound, version.content, language, base_url, lambda:
                    run_artifact_code(version.artifact, version.content, base_url=base_url, matrix=matrix,
                                      language=item.get("language")))
            else:
                outcome = {"passed": False, "skipped": True, "output": reason, "exit_code": None}
        refs = item["requirement_refs"] if "requirement_refs" in item else requirement_refs(case, case_version)
        result = record_result(run=run, case=case, case_version=case_version,
                               code_version=item.get("code_version"), refs=refs, outcome=outcome, scope=scope,
                               loaded_version=frozen)
        status = result.status
        is_flaky = (case.id, case_version, result.code_version) in unstable
        summary[status] += 1
        detail = {"code": case.code, "testcase_id": case.id, "result_id": result.id, "status": status,
                  "engine": outcome.get("engine", "pytest") if version else "",
                  "flaky": is_flaky}
        if result.evidence.get("flows"):
            detail["flow"] = next(iter(result.evidence["flows"].values()))
        if status == "skipped":
            detail["reason"] = reason or result.evidence["output"][:500]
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
        if status == "failed" and is_flaky:
            detail["flaky_note"] = "flaky 隔离：不自动建 BUG"
        if status == "failed":
            att = result.attribution
            detail["attribution"] = att
            if att.get("category") == "environment":
                detail["environment_note"] = "环境类失败，未自动建 BUG：" + att.get("reason", "")
        if status == "failed" and not is_flaky and \
                (detail.get("attribution") or {}).get("category") != "environment":
            from apps.defects.services import create_defect_from_failure
            defect, created, fp = create_defect_from_failure(
                project=case.project, testcase=case, execution_result=result,
                title=f"用例 {case.code}《{case.title}》执行失败",
                description=result.evidence["output"][:2000], user=user)
            detail["defect"] = {"id": defect.id, "code": defect.code, "created": created}
        summary["details"].append(detail)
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
        plan.last_run_at = now
        plan.next_run_at = compute_next_run(plan, from_dt=now)
        plan.save(update_fields=["last_run_at", "next_run_at"])
        ran.append({"plan_id": plan.id, "run_id": summary["run_id"], "total": summary["total"]})
    return ran
