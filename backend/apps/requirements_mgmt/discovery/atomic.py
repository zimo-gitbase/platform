"""Evidence-backed, reviewable atomic proposals. No model, history or fixture input."""
from __future__ import annotations

import hashlib
import json
import re

from django.db import transaction
from apps.projects.models import Project, ProductModule
from apps.requirements_mgmt.models import Requirement, RequirementVersion, RequirementEvidence, RequirementReviewIssue
from apps.requirements_mgmt.services import _next_code

KEY = re.compile(r"^[0-9a-f]{24}$")
MAX_CANDIDATES=800


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",",":")).encode()).hexdigest()


def ref_key(ref):
    return (ref.get("source_id"),ref.get("file"),ref.get("symbol"))


def valid_ref(ref):
    return isinstance(ref,dict) and type(ref.get("source_id")) is int and isinstance(ref.get("file"),str) and type(ref.get("line")) is int and bool(ref.get("sha256"))


def atomic_candidates(project, state, trace, technical_module_id=None):
    modules={m.stable_key.removeprefix("page:"):m for m in ProductModule.objects.filter(
        project=project,kind="page",stable_key__startswith="page:")}
    technical_modules=list(ProductModule.objects.filter(project=project,kind="technical").values("id","path","stable_key"))
    tech=None
    if technical_module_id is not None:
        if type(technical_module_id) is not int:raise ValueError("请选择本项目技术模块")
        tech=next((m for m in technical_modules if m["id"]==technical_module_id),None)
        if tech is None:raise ValueError("技术模块未获确认")
    rows={}
    gaps=[]
    linked=set()
    def unresolved(reason, action=None, source=None):
        item={"reason":reason}
        if action is not None:item["sequence"]=action.get("sequence")
        if valid_ref(source):item["source"]=source
        if item not in gaps and len(gaps)<1000:gaps.append(item)
    def emit(a,kind,identity,summary,condition,restriction,exception,expected,refs=(),target=None,confidence="low",request=None):
        if not isinstance(a.get("before"),dict):return
        before=a["before"];page=before.get("page_key")
        module=modules.get(page)
        if not module:
            unresolved("page_module_not_confirmed",a)
            return
        control=a.get("control") or {}
        label=str(control.get("label") or control.get("tag") or "")[:100].strip()
        if not label or a.get("action") not in ("click","click_point","press","fill"):
            unresolved("user_trigger_not_resolved",a);return
        # The ID depends on project page identity and rule semantics, not a
        # run's revision, action sequence, screenshot, temporary port or line shift.
        key="atom:"+digest([module.stable_key,kind,identity])
        runtime={"source_type":"runtime_state","revision":before.get("revision"),"sequence":a.get("sequence"),
                 "page_key":page,"after_page_key":(a.get("after") or {}).get("page_key"),
                 "screenshot_sha256":before.get("screenshot_sha256"),"status":a.get("status")}
        sources=[]
        observed=[runtime]
        if request and request.get("basis")=="trusted_event_initiator":
            observed.append({"source_type":"runtime_api","sequence":a.get("sequence"),
                **{k:request.get(k) for k in ("request_id","method","path","origin","network_scope","status","outcome","response_kind",
                   "response_keys","query_keys","basis")}})
        for typ,ref in refs:
            if valid_ref(ref):
                entry={"source_type":typ,**ref}
                if entry not in sources:sources.append(entry)
        if kind!="navigation" and not sources:
            unresolved("no_checkable_source",a);return
        if key in rows:
            for e in [*observed,*sources]:
                if e not in rows[key]["evidences"] and len(rows[key]["evidences"])<24:rows[key]["evidences"].append(e)
            return
        if len(rows)>=MAX_CANDIDATES:
            unresolved("atomic_budget");return
        trigger=f"在「{module.path}」执行「{label}」({a['action']})"
        rows[key]={"origin_key":key,"module_id":module.pk,"module":module.path,"kind":kind,
            "title":f"{label}：{summary}"[:300],"trigger":trigger,"preconditions":condition,
            "restrictions":restriction,"exceptions":exception,"expected":expected,
            "acceptance_criteria":f"Given 已进入「{module.path}」，且{condition}；When {trigger}；Then {expected}。"
             "需在独立环境验证，不以源码存在或HTTP成功作为通过。",
            "confidence":confidence,"review_status":"candidate","assertion_result":"not_checked",
            "evidence_basis":"observed_behavior" if kind=="navigation" else "static_candidate",
            "evidences":[*observed,*sources]}
        if target is not None:rows[key]["destination_module_id"]=target.pk

    for a in trace.get("actions",[]):
        before=a.get("before") or {};after=a.get("after") or {}
        if not before.get("page_key") or not before.get("render_settled",True):
            unresolved("page_observation_unsettled",a);continue
        source_module=modules.get(before["page_key"])
        if not source_module:
            unresolved("page_module_not_confirmed",a);continue
        destination=modules.get(after.get("page_key"))
        if destination and destination.pk!=source_module.pk and after.get("render_settled") is True and a.get("status") in ("performed","blocked_requests"):
            emit(a,"navigation",[str((a.get("control") or {}).get("label","")),destination.stable_key],
                 f"进入{destination.path}","入口可见且可操作；角色与业务数据前置条件待确认",
                 "只观察到此导航结果；其他入口或权限条件未验证","不可达、无权限及加载失败行为待确认",
                 f"导航到已识别页面「{destination.path}」，展示该页面对应状态",target=destination,confidence="medium")
        flow=a.get("component_flow") or {}
        if not a.get("handlers") and not a.get("requests"):
            unresolved("no_observed_handler_or_request",a)
        for rule in flow.get("rules",[]):
            src=rule.get("source");cond=rule.get("condition");effect=rule.get("effect")
            if not valid_ref(src) or not cond or not effect:continue
            # A function call alone is not a product outcome. Keep a review gap.
            if str(effect).startswith("调用 "):
                unresolved("effect_only_internal_call",a,src);continue
            polarity=rule.get("branch") is not False
            predicate=str(cond)+(" 成立" if polarity else " 不成立")
            emit(a,"frontend_branch",[ref_key(src),rule.get("kind"),predicate,effect],
                 f"{predicate}时{effect}",predicate+"；具体用户输入、角色与数据依赖待确认",
                 "按源码分支声明执行；尚未独立确认真实业务限制",
                 "该分支属于异常路径" if rule.get("kind")=="exception" else "异常及相反分支待独立核对",
                 f"预期观察 {effect} 对应的界面/数据效果（源码候选，具体业务呈现待确认）",[("code_ast",src)])
        for q in a.get("requests",[]):
            if q.get("basis")!="trusted_event_initiator":continue
            operation=(q.get("contract") or {}).get("operation")
            if operation and (q.get("contract") or {}).get("status") in ("candidate","conflict"):
                inputs=[*operation.get("parameters",[]),*operation.get("request",{}).get("fields",[])]
                for f in inputs:
                    src=f.get("source") or operation.get("source")
                    field=f.get("name")
                    if not field or not valid_ref(src):continue
                    restrictions=[]
                    if f.get("required"):restrictions.append(("required",True))
                    restrictions.extend((k,v) for k,v in f.get("constraints",{}).items())
                    for k,v in restrictions:
                        emit(a,"contract_constraint",[operation.get("route_id"),field,k,v],
                            f"{field} {k}={v}",f"执行匹配到的接口 {q.get('method')} {operation.get('template')}；其部署版本待确认",
                            f"接口声明字段 {field}：{k}={v}","不满足约束时的确切错误响应未被证明",
                            f"有效请求满足声明约束 {field} {k}={v}；无效输入的实际处置待单独核对",
                            [("openapi",src),("openapi",operation.get("source"))],request=q)
            bf=q.get("backend_flow") or {}
            for rule in bf.get("rules",[]):
                src=rule.get("source");cond=rule.get("condition");effect=rule.get("effect")
                if not valid_ref(src) or not cond or not effect:continue
                predicate=str(cond)+(" 不成立" if rule.get("branch") is False else " 成立")
                emit(a,"backend_branch",[ref_key(src),predicate,effect],f"{predicate}时{effect}",
                    predicate+"；接口入口与源码注册链匹配，运行版本未知",
                    f"仅在该语法分支的条件下；关联业务输入仍需确认",
                    effect if rule.get("kind")=="exception" or (rule.get("status") or 0)>=400 else "其它异常分支待核",
                    str(effect)+"；需隔离运行验证实际响应或状态",
                    [("code_ast",src),("code_ast",(q.get("implementation") or {}).get("source"))],request=q)
            for db in bf.get("database",[]):
                # Declaration constraints are not necessarily enforced by the live DB.
                # Never infer a business transaction, persistence or response from a query alone.
                for f in db.get("fields",[]):
                    for k,v in f.get("constraints",{}).items():
                        if k not in ("unique","null","blank","max_length","max_digits","decimal_places","MinValueValidator","MaxValueValidator") or k=="unique" and v is not True:continue
                        emit(a,"model_constraint",[ref_key(db["model_source"]),f["field"],k,v],
                            f"{db['model']}.{f['field']} {k}={v}",
                            f"进入与 {db['model']} 绑定的源代码数据操作；SQL实际执行未知",
                            f"模型字段 {f['field']} 声明 {k}={v}",
                            "校验错误、事务回滚及用户提示的实际行为待确认",
                            f"模型声明约束 {k}={v} 应作为核对目标，实际ORM/数据库执行与异常行为需隔离验证",
                            [("doc_config",f["source"]),("code_ast",db["source"]),("code_ast",db["model_source"])],request=q)
                for c in db.get("constraints",[]):
                    if c.get("conditional") is True:
                        unresolved("conditional_database_constraint",a,c.get("source"));continue
                    semantic=c.get("fields") or c.get("condition")
                    if not semantic:continue
                    label=", ".join(semantic) if isinstance(semantic,list) else str(semantic)
                    emit(a,"database_constraint",[ref_key(db["model_source"]),c["kind"],semantic],
                        f"{db['model']} {c['kind']} {label}","进入已匹配的数据库代码路径；数据库部署及执行未知",
                        f"模型声明约束 {c['kind']}：{label}","是否实际拒绝违规数据与回滚待确认",
                        f"隔离验证声明约束 {c['kind']}：{label} 的实际行为，不预判数据库结果",
                        [("doc_config",c["source"]),("code_ast",db["source"])],request=q)
    for a in trace.get("actions",[]):
        for reason in a.get("gaps",[]):unresolved(reason,a)
    for g in trace.get("gaps",[]):unresolved(g.get("reason","trace_gap"),source=g.get("source"))
    for g in trace.get("route_gaps",[]):unresolved(g.get("reason","route_gap"),source=g.get("source"))
    technical=[{"method":op.get("method"),"template":op.get("template"),"source":op.get("source"),
        "reason":"no_page_association"} for op in [*trace.get("unlinked_operations",[]),*trace.get("unlinked_endpoints",[])]]
    for g in trace.get("sql_schema_gaps",[]):unresolved(g.get("reason","sql_gap"),source=g.get("source"))
    # The operator may explicitly direct source-only SQL declarations to a
    # genuine technical directory. They are not assigned to arbitrary pages.
    if tech:
        unlinked={(d["source_id"],d["table"]) for d in trace.get("sql_unlinked_tables",[])}
        for table in trace.get("sql_schema_inventory",[]):
            if (table["source_id"],table["table"]) not in unlinked:continue
            for declaration in table["declarations"]:
                src=declaration.get("source")
                if not valid_ref(src):continue
                checks=[]
                kind=declaration["kind"]
                if kind in ("column","add_column"):
                    for k,v in declaration.get("constraints",{}).items():
                        if k in ("not_null","unique","primary_key") and v is True:
                            checks.append([declaration["field"],k,v])
                    if declaration.get("references"):checks.append([declaration["field"],"references",declaration["references"]])
                    size=re.search(r"\b(?:varchar|char|character varying)\s*\(\d+\)",declaration.get("type",""))
                    if size:checks.append([declaration["field"],"declared_type",size.group(0)])
                elif kind in ("primary_key","unique","foreign_key","unique_index") and not declaration.get("conditional"):
                    checks.append([declaration.get("fields",[]),kind,declaration.get("references",True)])
                elif kind in ("check","row_policy_declaration","row_security_declaration","alter_column") or declaration.get("conditional"):
                    unresolved("sql_migration_or_policy_needs_review",source=src)
                for check in checks:
                    key="atom:"+digest([tech["stable_key"],"sql_technical",table["source_id"],table["table"],check])
                    evidence={"source_type":"doc_config",**src}
                    if key in rows:
                        if evidence not in rows[key]["evidences"] and len(rows[key]["evidences"])<24:rows[key]["evidences"].append(evidence)
                        continue
                    if len(rows)>=MAX_CANDIDATES:
                        unresolved("atomic_budget");break
                    label=f"{table['table']} · {check[0]} · {check[1]}={check[2]}"
                    rows[key]={"origin_key":key,"module_id":tech["id"],"module":tech["path"],"kind":"sql_technical",
                        "title":label[:300],"trigger":f"隔离数据库中对 {table['table']} 的相关写入或约束校验",
                        "preconditions":"先确认目标数据库版本、迁移顺序及约束实际部署；未与页面操作绑定",
                        "restrictions":label,"exceptions":"违规输入的数据库/业务返回、事务及回滚待确认",
                        "expected":"核对源码声明的约束是否在目标数据库实际生效，不推断具体错误码",
                        "acceptance_criteria":f"Given 隔离数据库已确认版本及 {label} 声明对应的实际约束；When 执行合规与违规数据操作；Then 核对约束是否生效并记录实际状态和异常；不修改生产数据。",
                        "confidence":"low","review_status":"candidate","assertion_result":"not_checked",
                        "evidence_basis":"technical_sql_declaration","evidences":[evidence]}
    values=list(rows.values())
    return {"session_id":state.get("session_id"),"revision":state["revision"],"candidates":values,
            "gaps":gaps,"unassigned_technical":technical[:1000],"unassigned_technical_count":len(technical),"unassigned_database":trace.get("sql_unlinked_tables",[]),"technical_modules":[{"id":m["id"],"path":m["path"]} for m in technical_modules],"source_snapshots":trace.get("snapshots",[]),"complete":False,"assertion_result":"not_checked",
            "fingerprint":digest([state.get("session_id"),state["revision"],trace.get("snapshots",[]),values,gaps])}


@transaction.atomic
def save_reviewed(project,user,report,selected):
    """Explicit only. Stable key dedup; no overwrite, archive or history-driven mining."""
    Project.objects.select_for_update().get(pk=project.pk)
    if not isinstance(selected,list) or not selected or len(selected)>MAX_CANDIDATES or any(not isinstance(x,str) for x in selected):
        raise ValueError("请选择需保存的候选原子需求")
    selected=set(selected)
    rows={c["origin_key"]:c for c in report["candidates"]}
    if not selected<=rows.keys():raise ValueError("候选需求已变化，请重新预览")
    result={"created":[],"existing":[]}
    for key in sorted(selected):
        row=rows[key]
        module=ProductModule.objects.filter(project=project,pk=row["module_id"],kind="technical" if row["kind"]=="sql_technical" else "page").first()
        if not module:raise ValueError("模块已变化，请重新预览")
        req=Requirement.objects.filter(project=project,origin_key=key).first()
        if req:
            result["existing"].append({"id":req.pk,"code":req.code});continue
        content="\n".join([f"功能：{row['title']}",f"触发：{row['trigger']}",f"前置条件：{row['preconditions']}",
            f"业务限制：{row['restrictions']}",f"异常处理：{row['exceptions']}",f"预期：{row['expected']}",
            "证据状态：候选需求，经人工选择入库，未完成业务验收。"])
        req=Requirement.objects.create(project=project,code=_next_code(project),title=row["title"],module=module.path,
            module_node=module,origin_key=key,confidence=row["confidence"],owner=user,status="active")
        ver=RequirementVersion.objects.create(requirement=req,version_no=1,content=content,
            acceptance_criteria=row["acceptance_criteria"],source="mined",created_by=user,change_note="基于已核对页面和证据生成的人工选入候选")
        for e in row["evidences"]:
            typ=e["source_type"]
            if typ=="runtime_state":
                RequirementEvidence.objects.create(requirement_version=ver,source_type=typ,
                    file_path="browser:"+str(report["session_id"]),source_ref=str(e.get("sequence") or ""),
                    content_hash=str(e.get("screenshot_sha256") or "")[:64],
                    snippet=json.dumps(e,ensure_ascii=False),confidence="medium")
            elif typ=="runtime_api":
                RequirementEvidence.objects.create(requirement_version=ver,source_type=typ,
                    file_path="browser-request:"+str(e.get("request_id") or "")[:100],source_ref=str(e.get("sequence") or ""),
                    snippet=json.dumps(e,ensure_ascii=False),confidence="medium")
            else:
                RequirementEvidence.objects.create(requirement_version=ver,source_type=typ,
                    file_path=e["file"][:500],line_number=e["line"],repo_role=str(e.get("role",""))[:20],
                    source_ref=f"source:{e['source_id']}:{e.get('commit') or e.get('sha256')}"[:500],
                    content_hash=e["sha256"][:64],snippet=str(e.get("symbol",""))[:160],confidence="medium")
        RequirementReviewIssue.objects.create(requirement=req,category="scenario_gap",
            description="人工选择入库并不代表业务验收。须核对真实功能意图、异常及边界；未证明的约束仍需验证。",
            fix_suggestion="在隔离环境按验收标准验证正向与反例；确认业务规则后关闭复核问题。")
        result["created"].append({"id":req.pk,"code":req.code})
    return result
