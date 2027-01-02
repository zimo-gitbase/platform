"""项目隔离中间件：已登录用户只能访问自己拥有/被授权的项目 API。

解析 URL 里的项目/用例/需求/缺陷/代码/执行对象，查所属项目后校验成员；
未登录（本地开发）或 PLATFORM_ENFORCE_PROJECT_ISOLATION=0 时放行。
"""
from __future__ import annotations

import os

from django.http import JsonResponse


def _flag() -> bool:
    return os.environ.get("PLATFORM_ENFORCE_PROJECT_ISOLATION", "1") != "0"


def _resolve_project_id(kw: dict) -> int | None:
    if kw.get("project_id"):
        return int(kw["project_id"])
    from apps.projects.models import Project
    if kw.get("case_id"):
        from apps.testcases.models import TestCase
        return TestCase.objects.filter(id=kw["case_id"]).values_list("project_id", flat=True).first()
    if kw.get("req_id"):
        from apps.requirements_mgmt.models import Requirement
        return Requirement.objects.filter(id=kw["req_id"]).values_list("project_id", flat=True).first()
    if kw.get("defect_id"):
        from apps.defects.models import Defect
        return Defect.objects.filter(id=kw["defect_id"]).values_list("project_id", flat=True).first()
    if kw.get("artifact_id"):
        from apps.codegen.models import TestCodeArtifact
        return TestCodeArtifact.objects.filter(id=kw["artifact_id"]).values_list(
            "testcase__project_id", flat=True).first()
    if kw.get("result_id"):
        from apps.executions.models import ExecutionResult
        return ExecutionResult.objects.filter(id=kw["result_id"]).values_list(
            "testcase__project_id", flat=True).first()
    if kw.get("plan_id"):
        from apps.executions.models import TestPlan
        return TestPlan.objects.filter(id=kw["plan_id"]).values_list("project_id", flat=True).first()
    if kw.get("reproduction_id"):
        from apps.projects.models import ReproductionCase
        return ReproductionCase.objects.filter(id=kw["reproduction_id"]).values_list(
            "project_id", flat=True).first()
    if kw.get("device_id"):
        from apps.executions.models import AppiumDevice
        return AppiumDevice.objects.filter(id=kw["device_id"]).values_list(
            "project_id", flat=True).first()
    if kw.get("batch_id"):
        from apps.testcases.models import TestDataBatch
        return TestDataBatch.objects.filter(id=kw["batch_id"]).values_list(
            "project_id", flat=True).first()
    if kw.get("check_id"):
        from apps.projects.models import TaskCheck
        return TaskCheck.objects.filter(id=kw["check_id"]).values_list(
            "project_id", flat=True).first()
    if kw.get("job_id"):
        from apps.testcases.models import CoverageJob
        return CoverageJob.objects.filter(id=kw["job_id"]).values_list(
            "project_id", flat=True).first()
    if kw.get("recipe_id"):
        from apps.projects.models import EnvRecipe
        return EnvRecipe.objects.filter(id=kw["recipe_id"]).values_list(
            "project_id", flat=True).first()
    if kw.get("run_id"):
        # run_id 在多个域复用：按模型依次解析
        from apps.testcases.models import ExploratoryRun
        from apps.secscan.models import SecurityRun
        from apps.pipeline.models import PipelineRun
        for model in (ExploratoryRun, SecurityRun, PipelineRun):
            pid = model.objects.filter(id=kw["run_id"]).values_list(
                "project_id", flat=True).first()
            if pid is not None:
                return pid
    return None


class ProjectIsolationMiddleware:
    """process_view 阶段校验（此时 URL kwargs 已解析）。"""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        if not request.path.startswith("/api/"):
            return None
        # Soft-deleted projects are not accessible even in local development,
        # with project isolation disabled, or as a system superuser. Direct
        # asset detail queries use the same visible default managers.
        explicit = (view_kwargs or {}).get("project_id")
        if explicit is not None:
            from apps.projects.models import Project
            if Project.all_objects.filter(pk=explicit, deleted_at__isnull=False).exists():
                return JsonResponse({"error": "项目已删除或不存在"}, status=404)
        if not _flag():
            return None
        user = getattr(request, "user", None)
        if user is None or not getattr(user, "is_authenticated", False):
            return None
        if getattr(user, "is_superuser", False):
            return None
        project_id = _resolve_project_id(view_kwargs or {})
        if project_id is None:
            return None
        from apps.projects.models import Project, ProjectMember
        member = ProjectMember.objects.filter(project_id=project_id, user=user).first()
        is_owner = Project.objects.filter(id=project_id, owner=user).exists()
        if not member and not is_owner:
            return JsonResponse({"error": "无权访问该项目（未加入成员）"}, status=403,
                                json_dumps_params={"ensure_ascii": False})
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            # developer 允许操作被指派的 defect（由 defect 视图进一步校验指派人）
            if (view_kwargs or {}).get("defect_id") and member and member.role == "developer":
                return None
            if not is_owner and (not member or member.role not in ("owner", "admin", "tester")):
                return JsonResponse({"error": "无写权限（当前角色为只读或无写权限）"}, status=403,
                                    json_dumps_params={"ensure_ascii": False})
        return None
