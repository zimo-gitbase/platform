"""统一功能模块工具与归类接口（需求 / 用例 / 缺陷共用一套按 / 分层的模块路径）。"""
from __future__ import annotations

from django.shortcuts import get_object_or_404
from django.views.decorators.csrf import csrf_exempt

from apps.core.api import current_operator, can_write_project, fail, ok, parse_body
from apps.core.audit import log_audit
from apps.projects.models import Project, ProductModule


def normalize_module(raw) -> str:
    """规范化模块路径：去掉首尾斜杠/空白、折叠重复斜杠，最长 120 字符。"""
    if raw is None:
        return ""
    parts = [seg.strip() for seg in str(raw).replace("\\", "/").split("/") if seg.strip()]
    return "/".join(parts)[:120]


@csrf_exempt
def set_asset_module_view(request, project_id: int):
    """POST /api/projects/<project_id>/set-module  body: {kind, id, module}"""
    if request.method != "POST":
        return fail("仅支持 POST", status=405)
    project = get_object_or_404(Project, id=project_id)
    if not can_write_project(current_operator(request),project):
        return fail("无项目写权限",403)
    data = parse_body(request)
    kind = str(data.get("kind") or "").strip().lower()
    obj_id = data.get("id")
    module = normalize_module(data.get("module"))
    node = None
    if data.get("module_id") is not None:
        node=ProductModule.objects.filter(project=project,pk=data["module_id"]).first()
        if not node:return fail("模块不属于当前项目",400)
        module=node.path
    elif module:
        node=ProductModule.objects.filter(project=project,path=module).first()

    if kind == "requirement":
        from apps.requirements_mgmt.models import Requirement
        obj = get_object_or_404(Requirement, id=obj_id, project=project)
    elif kind == "testcase":
        from apps.testcases.models import TestCase
        obj = get_object_or_404(TestCase, id=obj_id, project=project)
    elif kind == "defect":
        from apps.defects.models import Defect
        obj = get_object_or_404(Defect, id=obj_id, project=project)
    else:
        return fail("kind 必须是 requirement / testcase / defect")

    old_module = obj.module
    obj.module = module
    obj.module_node=node
    obj.save(update_fields=["module","module_node","updated_at"])
    log_audit(
        current_operator(request),
        f"{kind}.set_module",
        kind,
        obj.id,
        {"project_id": project.id, "from": old_module, "to": module},
    )
    return ok({"kind": kind, "id": obj.id, "module": obj.module,"module_id":obj.module_node_id})
