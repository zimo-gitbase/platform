"""需求覆盖补齐：把未覆盖需求批量补上用例。

两种模式：
- rule：每个需求生成 N 条骨架用例（秒级，保证「每个需求至少一条」这条底线）；
- llm：前 ai_limit 条需求走 AI 结构化生成（带步骤/期望），其余仍走规则，避免整体被 LLM 卡住。

任务在后台线程跑，进度落在 CoverageJob；可取消；默认跳过已覆盖需求（幂等）。
"""
from __future__ import annotations

import threading

from django.db import close_old_connections
from django.utils import timezone


def _thin_requirements(project, min_cases: int):
    from apps.requirements_mgmt.models import Requirement
    from apps.traceability.models import RequirementCaseLink
    rows = Requirement.objects.filter(project=project).order_by("code")
    counts = {}
    for req_id in RequirementCaseLink.objects.filter(requirement__project=project) \
            .values_list("requirement_id", flat=True):
        counts[req_id] = counts.get(req_id, 0) + 1
    return [r for r in rows if counts.get(r.id, 0) < max(1, min_cases)]


def _uncovered_requirements(project):
    from apps.requirements_mgmt.models import Requirement
    from apps.traceability.models import RequirementCaseLink
    covered = RequirementCaseLink.objects.filter(requirement__project=project) \
        .values_list("requirement_id", flat=True)
    return list(Requirement.objects.filter(project=project).exclude(id__in=covered).order_by("code"))


def _rule_specs(requirement, count: int) -> list[dict]:
    from .standard import compose_title
    base = (requirement.title or requirement.code).split(" ", 1)[-1]
    subject = f"{requirement.code} {base}"[:80]
    specs = [
        {"title": compose_title(subject, "正常流程", "行为与需求描述一致"), "priority": "P0",
         "steps": [{"action": f"按需求 {requirement.code} 逐条验证：{base}", "expected": "行为与需求描述一致"},
                   {"action": "记录实际结果与需求差异", "expected": "无差异或明确列出偏差"}]},
        {"title": compose_title(subject, "异常与边界输入", "被明确拒绝且提示可理解"), "priority": "P1",
         "steps": [{"action": "构造非法/缺失/边界输入", "expected": "被明确拒绝且提示可理解，不出现 5xx"}]},
        {"title": compose_title(subject, "无权限访问", "403 或等价拒绝且不泄露数据"), "priority": "P2",
         "steps": [{"action": "用无权限账号访问", "expected": "403/等价拒绝，不泄露数据"}]},
    ]
    return specs[:max(1, count)]


def run_job(job_id: int) -> None:
    from .models import CoverageJob
    from .services import create_testcase
    from apps.requirements_mgmt.models import Requirement
    from apps.core import ai_actions

    close_old_connections()
    job = CoverageJob.objects.get(id=job_id)
    project = job.project
    if job.target == "all":
        requirements = list(Requirement.objects.filter(project=project).order_by("code"))
    elif job.target == "thin":
        requirements = _thin_requirements(project, job.per_requirement)
    else:
        requirements = _uncovered_requirements(project)
    if job.mode == "llm" and job.ai_limit:
        requirements = requirements[:job.ai_limit]
    job.total = len(requirements)
    job.save(update_fields=["total", "updated_at"])

    created_total = 0
    for index, requirement in enumerate(requirements, start=1):
        job.refresh_from_db(fields=["status"])
        if job.status == "cancelled":
            break
        try:
            if job.mode == "llm":
                out = ai_actions.generate_cases_for_requirement(
                    requirement, create=True, limit=max(1, job.per_requirement), user=job.created_by)
                created_total += int(out.get("count") or 0)
            else:
                for spec in _rule_specs(requirement, job.per_requirement):
                    create_testcase(project, spec["title"][:120], kind="api", user=job.created_by,
                                    steps=spec["steps"], requirement=requirement, origin="rule")
                    created_total += 1
        except Exception as exc:  # 单个需求失败不拖垮整批
            job.error = (job.error + f"\n{requirement.code}: {exc}")[-2000:]
        job.processed = index
        job.created_cases = created_total
        if index % 5 == 0 or index == len(requirements):
            job.save(update_fields=["processed", "created_cases", "error", "updated_at"])

    job.refresh_from_db()
    if job.status != "cancelled":
        job.status = "done"
    job.finished_at = timezone.now()
    job.save(update_fields=["status", "finished_at", "updated_at"])
    close_old_connections()


def start_job(project, *, mode: str = "rule", per_requirement: int = 1, ai_limit: int = 0,
              only_uncovered: bool = True, target: str = "", user=None, background: bool = True):
    from .models import CoverageJob
    job = CoverageJob.objects.create(
        project=project, mode=mode if mode in ("rule", "llm") else "rule",
        per_requirement=max(1, min(int(per_requirement or 1), 5)),
        ai_limit=max(0, min(int(ai_limit or 0), 500)),
        only_uncovered=bool(only_uncovered),
        target=(target if target in ("uncovered", "thin", "all")
                else ("uncovered" if only_uncovered else "all")),
        created_by=user)
    if background:
        threading.Thread(target=run_job, args=(job.id,), daemon=True).start()
    else:
        run_job(job.id)
    return job


def cancel_job(job):
    if job.status == "running":
        job.status = "cancelled"
        job.finished_at = timezone.now()
        job.save(update_fields=["status", "finished_at", "updated_at"])
    return job


def serialize(job) -> dict:
    return {"id": job.id, "mode": job.mode, "status": job.status,
            "per_requirement": job.per_requirement, "ai_limit": job.ai_limit,
            "only_uncovered": job.only_uncovered, "target": job.target,
            "total": job.total, "processed": job.processed, "created_cases": job.created_cases,
            "error": job.error, "started_at": job.created_at.isoformat() if job.created_at else None,
            "finished_at": job.finished_at.isoformat() if job.finished_at else None}
