"""Project soft deletion and explicitly authorized task stopping.

All historical rows are retained; ordinary managers exclude the archived
project and its assets. Never delete a repository, external DB or local file.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from django.core import signing
from django.db import IntegrityError, OperationalError, transaction
from django.db.models import Q
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.utils import timezone
import requests

from apps.core.api import current_operator, parse_body
from apps.core.models import AuditLog
from apps.core.permissions import can_delete_project
from apps.core.project_visibility import project_inventory
from .models import Project

SALT = "platform.project_soft_delete.v2"
# (active states, Chinese label, cooperative stop supported)
ACTIVE = {
    "requirements_mgmt.requirementreversejob": (("running",), "逆向需求生成", True),
    "requirements_mgmt.requirementminingrun": (("pending","running"), "需求挖掘", True),
    "testcases.coveragejob": (("running",), "覆盖率补齐", True),
    "testcases.exploratoryrun": (("running","queued"), "探索式测试", False),
    "elements.crawljob": (("running",), "页面元素采集", True),
    "projects.apifuzzrun": (("running","cancelling"), "接口 Fuzz", True),
    "projects.envrecipe": (("running",), "测试运行环境", False),
    "pipeline.pipelinerun": (("running",), "全流程测试", True),
    "perf.perfrun": (("running",), "性能测试", False),
    "secscan.securityrun": (("running",), "安全测试", False),
    "chaos.chaosrun": (("running",), "故障注入测试", False),
    "executions.executionrun": (("running","queued"), "测试执行", True),
    "codegen.debugrun": (("running",), "代码调试", False),
    "executions.appiumdevice": (("busy",), "Appium 设备占用", False),
}
IMPACT = {
    "projects.project":"项目", "projects.productmodule":"功能模块",
    "requirements_mgmt.requirement":"需求", "requirements_mgmt.requirementdocument":"需求文档",
    "testcases.testcase":"测试用例", "defects.defect":"缺陷",
    "executions.testplan":"测试计划", "executions.executionrun":"执行记录",
    "executions.executionresult":"执行结果", "requirements_mgmt.projectcodesource":"源码登记",
    "projects.projectmember":"成员关系",
}
UUID = re.compile(r"^[0-9a-f-]{36}$")


def _fail(message, status=400):
    return JsonResponse({"ok":False,"error":message},status=status)


def _owner(project_id, operator, lock=False):
    qs = Project.objects.select_for_update() if lock else Project.objects.all()
    p = qs.filter(pk=project_id).first()
    return p if p and can_delete_project(operator,p) else None


def _chunks(ids,size=300):
    ids=sorted(ids)
    for start in range(0,len(ids),size):
        yield ids[start:start+size]


def _tasks(rows):
    tasks=[]
    for model, ids in rows.items():
        label=model._meta.label_lower
        if label not in ACTIVE:
            continue
        states,title,cancellable=ACTIVE[label]
        found=[]
        for batch in _chunks(ids):
            qs=model.all_objects.filter(pk__in=batch,status__in=states)
            if label=="executions.appiumdevice":
                qs=qs.filter(Q(lease_until__gt=timezone.now())|Q(lease_until__isnull=True))
            found.extend(qs.values_list("pk",flat=True))
        if found:
            tasks.append({"kind":label,"label":title,"ids":sorted(found),"count":len(found),"can_stop":cancellable})
    return sorted(tasks,key=lambda t:t["kind"])


def _runner_post(path, owner):
    from apps.elements.browser_sessions import _runner_base
    token=os.environ.get("EXECUTOR_TS_TOKEN","")
    rsp=requests.post(_runner_base()+path,json={"owner":owner},
                      headers={"Authorization":f"Bearer {token}"} if token else {},
                      timeout=(0.8,2),allow_redirects=False)
    result=rsp.json()
    if rsp.status_code!=200 or not isinstance(result,dict) or not result.get("ok"):
        raise ValueError("Runner unavailable")
    return result


def _runtime_status(project,operator=None):
    ids={project.owner_id,*project.members.values_list("user_id",flat=True)}
    if operator is not None:ids.add(operator.pk)
    if len(ids)>100:return "unavailable",[]
    sessions=[]
    try:
        for uid in sorted(ids):
            owner=f"p{project.pk}:u{uid}"
            for prefix, field, key, kind in (("browser-sessions","sessions","session_id","browser"),
                                               ("runtime-previews","previews","runtime_id","preview")):
                result=_runner_post(f"/{prefix}/list",owner)
                if not isinstance(result.get(field),list):raise ValueError()
                for s in result[field]:
                    sid=s.get(key)
                    if not isinstance(sid,str) or not UUID.fullmatch(sid):raise ValueError()
                    sessions.append({"kind":kind,"owner":owner,"id":sid})
    except (requests.RequestException,ValueError,AttributeError):
        return "unavailable",sessions
    return ("active" if sessions else "checked"),sessions


def _master(project):
    from apps.aimaster.harness import get_active_project_session
    sess=get_active_project_session(project.pk)
    return sess.session_id if sess else None


def _snapshot(project,rows,operator):
    inventory={m._meta.label_lower:sorted(ids) for m,ids in rows.items() if ids}
    counts={label:len(ids) for label,ids in inventory.items()}
    digest=hashlib.sha256(json.dumps(inventory,sort_keys=True,separators=(",",":")).encode()).hexdigest()
    payload={"project_id":project.pk,"owner_id":project.owner_id,"operator_id":operator.pk,
             "key":project.key,"name":project.name,"inventory":digest}
    impact=[{"label":text,"count":counts.get(key,0)} for key,text in IMPACT.items()]
    other=sum(counts.values())-sum(item["count"] for item in impact)
    if other:impact.append({"label":"其他关联记录（版本、证据、配置等）","count":other})
    return payload,impact,sum(counts.values())


def _inspection(project,operator):
    rows=project_inventory(project.pk)
    payload,impact,total=_snapshot(project,rows,operator)
    tasks=_tasks(rows)
    runtime,sessions=_runtime_status(project,operator)
    master=_master(project)
    signature={"jobs":[[t["kind"],t["ids"]] for t in tasks],
               "sessions":sorted([[s["kind"],s["owner"],s["id"]] for s in sessions]),"master":master}
    blockers=[f'{t["label"]}：{t["count"]} 条运行中或待执行记录。'+
              ("可在此提交终止请求。" if t["can_stop"] else "此任务需先从对应功能停止。")
              for t in tasks]
    if sessions:blockers.append("内置浏览器或源码预览仍在运行，可在此关闭。")
    if master:blockers.append("AI Master 会话仍在运行，可在此停止。")
    payload["active"]=signature
    response={"ok":True,"project":{"id":project.pk,"name":project.name,"key":project.key},
              "impact":impact,"total_records":total,"blockers":blockers,"tasks":tasks,
              "runtime_check":runtime,"runtime_sessions":len(sessions),"master_active":bool(master),
              "can_stop":any(t["can_stop"] for t in tasks) or bool(sessions) or bool(master),
              "stop_confirmation":signing.dumps({**payload,"purpose":"stop"},salt=SALT),
              "confirmation":signing.dumps({**payload,"purpose":"delete"},salt=SALT) if not blockers else None,
              "soft_delete":True,"external_files_deleted":False}
    return payload,response,tasks,sessions,master


def _response(data):
    r=JsonResponse(data,json_dumps_params={"ensure_ascii":False});r["Cache-Control"]="no-store";return r


def _proof(data,project_id,operator,purpose):
    if not isinstance(data,dict) or not isinstance(data.get("confirmation"),str) or len(data["confirmation"])>32768:
        return None
    try: proof=signing.loads(data["confirmation"],salt=SALT,max_age=600)
    except signing.BadSignature:return None
    if not isinstance(proof,dict) or proof.get("purpose")!=purpose or proof.get("project_id")!=project_id or proof.get("operator_id")!=operator.pk:
        return None
    return {k:v for k,v in proof.items() if k!="purpose"}


@csrf_exempt
def delete_preview(request,project_id):
    if request.method!="GET":return _fail("仅支持 GET",405)
    operator=current_operator(request)
    project=_owner(project_id,operator)
    if project is None:return _fail("项目不存在或无删除权限",404)
    _,response,_,_,_=_inspection(project,operator)
    return _response(response)


def _request_stop(project,operator,tasks,sessions,master):
    from django.apps import apps
    from apps.projects.fuzz import cancel_fuzz_run
    results=[]
    for task in tasks:
        if not task["can_stop"]:continue
        model=apps.get_model(task["kind"])
        count=0
        if task["kind"]=="projects.apifuzzrun":
            for rid in task["ids"]:
                cancel_fuzz_run(rid,user=operator);count+=1
        else:
            fields={f.name for f in model._meta.fields}
            values={"status":"cancelled"}
            if "cancel_requested" in fields:values["cancel_requested"]=True
            if "finished_at" in fields:values["finished_at"]=timezone.now()
            if "updated_at" in fields:values["updated_at"]=timezone.now()
            if "stage" in fields:values["stage"]="已请求终止"
            for batch in _chunks(task["ids"]):
                count+=model.objects.filter(pk__in=batch,status__in=ACTIVE[task["kind"]][0]).update(**values)
        results.append({"label":task["label"],"count":count,"status":"stop_requested"})
    if master:
        from apps.aimaster.harness import cancel_session
        if cancel_session(master):results.append({"label":"AI Master","count":1,"status":"stop_requested"})
    # Close only previously observed sessions for this project/member. Runner
    # can be disconnected; never report closure without a successful response.
    for s in sorted(sessions,key=lambda item:item["kind"]=="preview"):
        prefix="browser-sessions" if s["kind"]=="browser" else "runtime-previews"
        try:
            _runner_post(f"/{prefix}/{s['id']}/close",s["owner"])
            results.append({"label":"内置浏览器" if s["kind"]=="browser" else "源码预览","count":1,"status":"closed"})
        except (requests.RequestException,ValueError):
            results.append({"label":"Runner 会话","count":1,"status":"stop_unverified"})
    AuditLog.objects.create(actor=operator,action="project_stop_requested",object_type="project",
                            object_id=str(project.pk),detail={"project_id":project.pk,"results":results})
    return results


@csrf_exempt
def stop_project_tasks(request,project_id):
    if request.method!="POST":return _fail("仅支持 POST",405)
    operator=current_operator(request);data=parse_body(request)
    if not isinstance(data,dict) or data.get("confirm_stop") is not True:
        return _fail("请明确确认终止该项目任务",400)
    proof=_proof(data,project_id,operator,"stop")
    if proof is None:return _fail("终止确认已过期或无效，请重新检查",409)
    project=_owner(project_id,operator)
    if project is None:return _fail("项目不存在或无删除权限",404)
    fresh,_,tasks,sessions,master=_inspection(project,operator)
    if fresh!=proof:return _fail("项目任务或数据已变化，请重新检查",409)
    results=_request_stop(project,operator,tasks,sessions,master)
    # Supervised Fuzz must acknowledge child process exit before deletion.
    from .models import ApiFuzzRun
    deadline=time.monotonic()+4
    while time.monotonic()<deadline and ApiFuzzRun.objects.filter(project=project,status="cancelling").exists():
        time.sleep(0.2)
    _,response,_,_,_=_inspection(project,operator)
    response["stop_results"]=results
    return _response(response)


@csrf_exempt
def delete_project(request,project_id):
    if request.method!="POST":return _fail("仅支持 POST",405)
    operator=current_operator(request);data=parse_body(request)
    if not isinstance(data,dict) or data.get("confirm") is not True or data.get("runtime_stopped") is not True:
        return _fail("需先预览影响范围并明确确认软删除及运行状态",400)
    proof=_proof(data,project_id,operator,"delete")
    if proof is None:return _fail("删除确认无效或已过期，请重新检查",409)
    try:
        with transaction.atomic():
            project=_owner(project_id,operator,lock=True)
            if project is None:return _fail("项目不存在或无删除权限",404)
            if data.get("confirm_key")!=project.key:return _fail("请输入完全一致的项目标识",400)
            fresh,response,_,_,_=_inspection(project,operator)
            if fresh!=proof:return _fail("项目数据或任务已变化，请重新检查",409)
            if response["blockers"]:return _fail("仍有运行任务，请先终止并重新检查",409)
            project.deleted_at=timezone.now()
            project.deleted_by=operator
            project.save(update_fields=["deleted_at","deleted_by","updated_at"])
            AuditLog.objects.create(actor=operator,action="project_soft_deleted",object_type="project",
                                    object_id=str(project_id),detail={"project_id":project_id,
                                     "retained_records":response["total_records"],
                                     "runtime_check":response["runtime_check"]})
    except (IntegrityError,OperationalError):
        return _fail("项目存在并发变化，已回滚，请重新检查",409)
    return _response({"ok":True,"deleted_project_id":project_id,
                      "soft_delete":True,"retained_records":response["total_records"],
                      "runtime_check":response["runtime_check"],"external_files_deleted":False})
