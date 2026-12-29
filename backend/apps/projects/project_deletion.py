"""Owner/system-superuser, explicitly confirmed deletion of a Platform project database scope.

Never remove a repository, target database, local source directory or generated
file. Django's collector is inspected before any deletion and then executed in
one transaction; cross-project relationships and running work fail closed.
"""
from __future__ import annotations

import hashlib
import json
import os
from collections import defaultdict
from functools import lru_cache

import requests
from django.core import signing
from django.db import DEFAULT_DB_ALIAS, IntegrityError, OperationalError, transaction
from django.db.models import ForeignKey, Q
from django.db.models.deletion import Collector, ProtectedError, RestrictedError
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.utils import timezone

from apps.core.api import current_operator, parse_body
from apps.core.models import AuditLog
from apps.core.permissions import can_delete_project
from .models import Project

SALT = "platform.project_deletion.v1"
ACTIVE = {
    "requirements_mgmt.requirementreversejob": ("running",),
    "requirements_mgmt.requirementminingrun": ("pending", "running"),
    "testcases.coveragejob": ("running",),
    "testcases.exploratoryrun": ("running", "queued"),
    "elements.crawljob": ("running",),
    "projects.apifuzzrun": ("running",),
    "projects.envrecipe": ("running",),
    "pipeline.pipelinerun": ("running",),
    "perf.perfrun": ("running",),
    "secscan.securityrun": ("running",),
    "chaos.chaosrun": ("running",),
    "executions.executionrun": ("running", "queued"),
    "codegen.debugrun": ("running",),
}
ACTIVE_LABELS = {
    "requirements_mgmt.requirementreversejob": "逆向需求生成",
    "requirements_mgmt.requirementminingrun": "需求挖掘",
    "testcases.coveragejob": "覆盖率补齐",
    "testcases.exploratoryrun": "探索式测试",
    "elements.crawljob": "页面元素采集",
    "projects.apifuzzrun": "接口 Fuzz",
    "projects.envrecipe": "测试运行环境",
    "pipeline.pipelinerun": "全流程测试",
    "perf.perfrun": "性能测试",
    "secscan.securityrun": "安全测试",
    "chaos.chaosrun": "故障注入测试",
    "executions.executionrun": "测试执行",
    "codegen.debugrun": "代码调试",
    "executions.appiumdevice": "Appium 设备占用",
}
IMPACT = {
    "projects.project": "项目",
    "projects.productmodule": "功能模块",
    "requirements_mgmt.requirement": "需求",
    "requirements_mgmt.requirementdocument": "需求文档",
    "testcases.testcase": "测试用例",
    "defects.defect": "缺陷",
    "executions.testplan": "测试计划",
    "executions.executionrun": "执行记录",
    "executions.executionresult": "执行结果",
    "requirements_mgmt.projectcodesource": "源码登记",
    "projects.projectmember": "成员关系",
}

class DeleteConflict(Exception):
    pass


def _fail(message, status=400):
    return JsonResponse({"ok": False, "error": message}, status=status)


def _owner(project_id, operator, *, lock=False):
    qs = Project.objects.select_for_update() if lock else Project.objects.all()
    project = qs.filter(pk=project_id).first()
    # Project membership and staff status alone cannot delete a project. An
    # actual existing platform superuser already has global project access.
    return project if project and can_delete_project(operator, project) else None


@lru_cache(maxsize=256)
def _project_paths(model, seen=()):
    """All forward FK paths to project ownership (including bridge records)."""
    if model is Project:
        return ("pk",)
    if model in seen:
        return ()
    paths = []
    for field in model._meta.fields:
        if not isinstance(field, ForeignKey):
            continue
        target = field.remote_field.model
        for path in _project_paths(target, seen + (model,)):
            paths.append(field.name + "__" + path)
    return tuple(paths)


def _ids(qs_or_objects):
    if hasattr(qs_or_objects, "values_list"):
        return set(qs_or_objects.order_by().values_list("pk", flat=True))
    return {obj.pk for obj in qs_or_objects}


def _chunks(values, size=300):
    values = sorted(values)
    for start in range(0, len(values), size):
        yield values[start:start+size]


def _collect(project):
    collector = Collector(using=DEFAULT_DB_ALIAS)
    try:
        collector.collect([project])
    except (ProtectedError, RestrictedError) as exc:
        raise DeleteConflict("存在受保护的关联记录，请先清理关联后重新预览。") from exc
    rows = defaultdict(set)
    for model, objects in collector.data.items():
        rows[model].update(_ids(objects))
    for qs in collector.fast_deletes:
        rows[qs.model].update(_ids(qs))

    # A cross-project cascade (even a link with two owning projects) is not
    # part of the selected scope. Check both slow and fast deletes.
    for model, ids in rows.items():
        paths = _project_paths(model)
        if not paths:
            if ids:
                raise DeleteConflict("存在无法确认项目归属的关联记录，已停止删除。")
            continue
        foreign = Q()
        for path in paths:
            foreign |= Q(**{path + "__isnull": False}) & ~Q(**{path: project.pk})
        for batch in _chunks(ids):
            if model._base_manager.filter(pk__in=batch).filter(foreign).exists():
                raise DeleteConflict("该项目存在跨项目关联，删除可能影响其他项目。请解除关联后重试。")

    # SET_NULL/SET_DEFAULT on an object not itself being removed would
    # mutate data outside the deletion scope, so refuse instead.
    for (field, _value), groups in collector.field_updates.items():
        for group in groups:
            model = getattr(group, "model", None) or field.model
            if _ids(group) - rows.get(model, set()):
                raise DeleteConflict("该项目存在指向外部记录的关联，已停止删除以保护其他项目。")
    return collector, rows


def _runtime_status(project, operator=None):
    """Check connected Runner sessions for project owners/members, no actions."""
    from apps.elements.browser_sessions import _runner_base
    ids = {project.owner_id, *project.members.values_list("user_id", flat=True)}
    if operator is not None:
        ids.add(operator.pk)
    if len(ids) > 100:
        return "unavailable", []
    token = os.environ.get("EXECUTOR_TS_TOKEN", "")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        for owner in sorted(ids):
            for path, field, label in (("/browser-sessions/list", "sessions", "内置浏览器会话"),
                                       ("/runtime-previews/list", "previews", "源码预览会话")):
                rsp = requests.post(_runner_base() + path, json={"owner":f"p{project.pk}:u{owner}"},
                                    headers=headers, timeout=(0.8, 1.5), allow_redirects=False)
                data = rsp.json()
                if rsp.status_code != 200 or not isinstance(data.get(field), list):
                    return "unavailable", []
                if data[field]:
                    return "active", [label + "仍在运行，请先关闭该项目的会话。"]
    except (requests.RequestException, ValueError, AttributeError):
        return "unavailable", []
    return "checked", []


def _blockers(project, rows, operator):
    blockers = []
    for model, ids in rows.items():
        label = model._meta.label_lower
        states = ACTIVE.get(label)
        if not states and label != "executions.appiumdevice":
            continue
        active = 0
        for batch in _chunks(ids):
            qs = model._base_manager.filter(pk__in=batch)
            if label == "executions.appiumdevice":
                qs = qs.filter(status="busy").filter(Q(lease_until__gt=timezone.now()) | Q(lease_until__isnull=True))
            else:
                qs = qs.filter(status__in=states)
            active += qs.count()
        if active:
            blockers.append(f"{ACTIVE_LABELS.get(label, model._meta.verbose_name)}：{active} 条运行中或待执行记录，请先停止。")
    from apps.aimaster.harness import get_active_project_session
    if get_active_project_session(project.pk):
        blockers.append("AI Master 会话仍在运行，请先停止。")
    runtime, messages = _runtime_status(project, operator)
    blockers.extend(messages)
    return blockers, runtime


def _snapshot(project, rows, operator):
    inventory = {m._meta.label_lower: sorted(ids) for m, ids in rows.items() if ids}
    counts = {label: len(ids) for label, ids in inventory.items()}
    digest = hashlib.sha256(json.dumps(inventory, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    payload = {"project_id": project.pk, "owner_id": project.owner_id, "operator_id": operator.pk, "key": project.key,
               "name": project.name, "inventory": digest}
    impact = [{"label": text, "count": counts.get(key, 0)} for key, text in IMPACT.items()]
    other = sum(counts.values()) - sum(item["count"] for item in impact)
    if other:
        impact.append({"label": "其他关联记录（版本、证据、配置等）", "count": other})
    return payload, impact, sum(counts.values())


@csrf_exempt
def delete_preview(request, project_id):
    if request.method != "GET":
        return _fail("仅支持 GET", 405)
    operator = current_operator(request)
    project = _owner(project_id, operator)
    if project is None:
        return _fail("项目不存在或仅项目所有者、系统超级管理员可删除", 404)
    try:
        _collector, rows = _collect(project)
        payload, impact, total = _snapshot(project, rows, operator)
        blockers, runtime = _blockers(project, rows, operator)
    except DeleteConflict as exc:
        return _fail(str(exc), 409)
    response = JsonResponse({"ok": True, "project": {"id": project.pk, "name": project.name, "key": project.key},
                             "impact": impact, "total_records": total, "blockers": blockers,
                             "runtime_check": runtime,
                             "confirmation": signing.dumps(payload, salt=SALT) if not blockers else None,
                             "external_files_deleted": False}, json_dumps_params={"ensure_ascii":False})
    response["Cache-Control"] = "no-store"
    return response


@csrf_exempt
def delete_project(request, project_id):
    if request.method != "POST":
        return _fail("仅支持 POST", 405)
    operator = current_operator(request)
    data = parse_body(request)
    if (not isinstance(data, dict) or data.get("confirm") is not True or data.get("runtime_stopped") is not True
            or not isinstance(data.get("confirmation"), str) or len(data["confirmation"]) > 8192):
        return _fail("需先预览影响范围并明确确认删除、停止项目运行环境", 400)
    try:
        proof = signing.loads(data["confirmation"], salt=SALT, max_age=600)
    except signing.BadSignature:
        return _fail("删除确认已过期或无效，请重新预览", 409)
    if not isinstance(proof, dict) or proof.get("project_id") != project_id or proof.get("operator_id") != operator.pk:
        return _fail("删除确认不属于当前项目或操作者", 403)
    try:
        with transaction.atomic():
            project = _owner(project_id, operator, lock=True)
            if project is None:
                return _fail("项目不存在或仅项目所有者、系统超级管理员可删除", 404)
            if data.get("confirm_key") != project.key:
                return _fail("请输入完全一致的项目标识", 400)
            collector, rows = _collect(project)
            current, _impact, total = _snapshot(project, rows, operator)
            if current != proof:
                return _fail("项目数据在预览后已变化，请重新预览", 409)
            blockers, _runtime = _blockers(project, rows, operator)
            if blockers:
                return _fail("项目仍有运行中的任务或会话，请先停止后重新预览", 409)
            deleted, _details = collector.delete()
            if deleted != total:
                raise DeleteConflict("实际删除范围与确认范围不一致，已回滚，请重新预览。")
            AuditLog.objects.create(actor=operator, action="project_deleted", object_type="project",
                                    object_id=str(project_id), detail={"project_id":project_id, "record_count":total})
    except (DeleteConflict, ProtectedError, RestrictedError, IntegrityError, OperationalError) as exc:
        message = str(exc) if isinstance(exc, DeleteConflict) else "删除过程中发现关联或并发变化，已回滚，请重新预览。"
        return _fail(message, 409)
    return JsonResponse({"ok": True, "deleted_project_id": project_id, "deleted_records": total,
                         "external_files_deleted": False})
