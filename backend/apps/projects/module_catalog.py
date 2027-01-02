"""Page-oriented project module directory; no route/file/table naming heuristics."""
from __future__ import annotations

import hashlib
import re
from django.db import transaction
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt

from apps.core.api import current_operator, can_write_project, parse_body
from .models import Project, ProductModule

_KEY=re.compile(r"^[0-9a-f]{24}$")

def _err(msg,status=400):return JsonResponse({"ok":False,"error":msg},status=status)

def _name(raw):
    if not isinstance(raw,str):raise ValueError("模块名称无效")
    name=" ".join(raw.split()).strip()
    if not name or len(name)>80 or any(c in name for c in "/\\"):
        raise ValueError("模块名称必须为 1–80 字且不能包含斜杠")
    return name

def _path(parent,name):
    value=f"{parent.path}/{name}" if parent else name
    if len(value)>120:raise ValueError("模块层级路径超过120字符")
    return value

def serialize(node):
    return {"id":node.pk,"parent_id":node.parent_id,"name":node.name,"path":node.path,
            "kind":node.kind,"stable_key":node.stable_key,"evidence":node.evidence}

def node_for_path(project_id,path):
    return ProductModule.objects.filter(project_id=project_id,path=path).first() if path else None

def _asset_models():
    from apps.requirements_mgmt.models import Requirement
    from apps.testcases.models import TestCase
    from apps.defects.models import Defect
    return Requirement,TestCase,Defect

@transaction.atomic
def create_manual(project,name,parent_id=None,kind="manual"):
    Project.objects.select_for_update().get(pk=project.pk)
    parent=None
    if parent_id is not None:
        parent=ProductModule.objects.filter(project=project,pk=parent_id).first()
        if not parent:raise ValueError("父模块不属于当前项目")
    name=_name(name)
    if kind not in ("manual","technical","pending"):raise ValueError("类型无效")
    path=_path(parent,name)
    old=ProductModule.objects.filter(project=project,path=path).first()
    if old:return old
    import uuid
    return ProductModule.objects.create(project=project,parent=parent,name=name,path=path,kind=kind,
        stable_key="manual:"+uuid.uuid4().hex)

@transaction.atomic
def rename_module(project,node_id,name):
    Project.objects.select_for_update().get(pk=project.pk)
    n=ProductModule.objects.select_for_update().filter(project=project,pk=node_id).first()
    if not n:raise ValueError("模块不存在")
    name=_name(name);old=n.path;new=_path(n.parent,name)
    if new==old:return n
    descendants=list(ProductModule.objects.select_for_update().filter(project=project,path__startswith=old+"/"))
    ids={x.pk for x in descendants}|{n.pk}
    proposed={n.pk:new,**{x.pk:new+x.path[len(old):] for x in descendants}}
    if any(len(p)>120 for p in proposed.values()):raise ValueError("子模块路径超过长度限制")
    if ProductModule.objects.filter(project=project,path__in=proposed.values()).exclude(pk__in=ids).exists():
        raise ValueError("模块名称与现有目录冲突")
    # No asset identity changes. Text path is maintained as a compatibility projection.
    n.name=name;n.path=new;n.save(update_fields=["name","path","updated_at"])
    for d in descendants:
        d.path=proposed[d.pk];d.save(update_fields=["path","updated_at"])
    for cls in _asset_models():
        for pk,path in proposed.items():
            cls.objects.filter(project=project,module_node_id=pk).update(module=path)
    return n

def page_candidates(state):
    """Only observed page transitions. Unknown same-page states/dialogs remain pending."""
    candidates={}
    def add(obs,parent=None,label="",kind="page",cause=None,confirmed_panel=False):
        if not isinstance(obs,dict):return None
        key=obs.get("page_key")
        if not isinstance(key,str) or not _KEY.fullmatch(key):return None
        key="page:"+key
        headings=obs.get("primary_headings") if "primary_headings" in obs else obs.get("headings")
        headings=headings or []
        nav=obs.get("nav_selection") or []
        inferred_label=nav[0].get("label") if len(nav)==1 and isinstance(nav[0],dict) else ""
        label=label or (obs.get("dialog_label") if obs.get("dialog") else inferred_label) or (headings[0] if headings else obs.get("title")) or "未命名页面"
        label=" ".join(str(label).replace("/","／").replace("\\","／").split())[:80] or "未命名页面"
        if key in candidates:
            existing=candidates[key]
            if existing["kind"]=="pending" and kind=="page" and cause and (not obs.get("dialog") or confirmed_panel):
                existing.update(kind="page",parent_key=parent if parent!=key else None,name=label,
                    evidence={"observation":obs,"transition":cause,"assertion_result":"not_checked"})
            if parent and parent!=existing["parent_key"] and parent!=key and parent not in existing["alternate_parents"]:
                existing["alternate_parents"].append(parent)
            return key
        candidates[key]={"stable_key":key,"parent_key":parent if parent!=key else None,"name":label,
            "kind":kind,"alternate_parents":[],"evidence":{"observation":obs,"transition":cause,"assertion_result":"not_checked"}}
        return key
    # A named panel is not promoted merely because it opens. Precompute proof
    # from real, same-panel tab switches whose selected item and content change.
    events=state.get("navigation_events",state.get("events",[]))
    panel_proofs={}
    def valid_key(value):return isinstance(value,str) and bool(_KEY.fullmatch(value))
    def panel_base(obs):
        return {**obs,"page_key":obs["panel_key"],"legacy_page_key":None}
    for event in events:
        if not isinstance(event,dict) or event.get("status") not in ("performed","blocked_requests") or event.get("action") not in ("click","click_point","press"):
            continue
        before,after=event.get("from_page"),event.get("to_page")
        control=event.get("control") or {}
        if not isinstance(before,dict) or not isinstance(after,dict):continue
        key=before.get("panel_key")
        if not valid_key(key) or key!=after.get("panel_key") or not before.get("dialog") or not after.get("dialog"):continue
        if before.get("render_settled") is False or after.get("render_settled") is False:continue
        group=control.get("panel_tab_group")
        def selection(obs):
            return next((x.get("label") for x in obs.get("panel_selection",[]) if isinstance(x,dict) and x.get("group_key")==group),None)
        old,new=selection(before),selection(after)
        if not group or not old or not new or old==new or new!=control.get("label"):continue
        if not before.get("panel_content_signature") or not after.get("panel_content_signature") or before["panel_content_signature"]==after["panel_content_signature"]:continue
        if not valid_key(before.get("page_key")) or not valid_key(after.get("page_key")) or before["page_key"]==after["page_key"]:continue
        proof=panel_proofs.setdefault(key,{})
        for obs,name in ((before,old),(after,new)):
            proof[obs["page_key"]]={"name":name,"event":event,"observation":obs}
    def add_panel_view(obs,base_key):
        proof=panel_proofs.get(obs.get("panel_key"),{}).get(obs.get("page_key"))
        if not proof:return None
        key=add(proof["observation"],base_key,proof["name"],"page",proof["event"],True)
        candidates[key]["evidence"]["promotion_basis"]="observed_distinct_panel_subview"
        return key
    root=state.get("root_observation")
    if isinstance(root,dict):
        add(panel_base(root) if valid_key(root.get("panel_key")) else root,kind="pending" if root.get("dialog") or root.get("render_settled") is False else "page")
    for event in events:
        if not isinstance(event,dict) or event.get("status") not in ("performed","blocked_requests") or event.get("action") not in ("click","click_point","press","back","navigate"):
            continue
        before,after=event.get("from_page"),event.get("to_page")
        if not isinstance(before,dict) or not isinstance(after,dict) or before.get("page_key")==after.get("page_key") or after.get("render_settled") is False:
            continue
        before_panel=before.get("panel_key")
        if valid_key(before_panel) and before.get("dialog"):
            base_key="page:"+before_panel
            if base_key not in candidates:add(panel_base(before),kind="pending")
            tab_key="page:"+before["page_key"]
            bk=tab_key if tab_key in candidates and candidates[tab_key]["kind"]=="page" else base_key
        else:
            bk=add(before,kind="pending" if before.get("dialog") or before.get("render_settled") is False else "page")
        after_panel=after.get("panel_key")
        if valid_key(after_panel) and after.get("dialog"):
            existing=candidates.get("page:"+after_panel)
            same_panel=before_panel==after_panel
            # The first actual opening establishes parent; internal tabs never
            # change the panel's parent, even when reached back from a tab.
            parent=existing.get("parent_key") if existing else (None if same_panel else bk)
            confirmed=bool(panel_proofs.get(after_panel) and parent in candidates and candidates[parent]["kind"]=="page")
            cause=existing["evidence"].get("transition") if existing else event
            base_key=add(panel_base(after),parent,after.get("dialog_label") or "", "page" if confirmed else "pending",cause,confirmed)
            if confirmed:
                candidates[base_key]["evidence"]["promotion_basis"]="observed_distinct_panel_navigation"
                candidates[base_key]["evidence"]["observed_subviews"]=list(panel_proofs[after_panel])
                if same_panel:add_panel_view(before,base_key)
                add_panel_view(after,base_key)
            continue
        # A panel close is a return, not a second entry or a new parent relationship.
        if before.get("dialog") and not after.get("dialog") and "page:"+str(after.get("page_key")) in candidates:
            continue
        # Back/explicit URL navigation shows a page but not its parent. A new unknown
        # entry is a pending candidate, not fabricated as child of previous page.
        if event["action"] in ("back","navigate"):
            add(after,kind="pending",cause=event)
            continue
        control=event.get("control") or {}
        prior_selection=before.get("nav_selection") or []
        new_selection=after.get("nav_selection") or []
        changed_content=bool(before.get("content_signature") and after.get("content_signature") and
                             before["content_signature"]!=after["content_signature"])
        # A required initial gate can be dismissed into an actually rendered selected page.
        # The gate stays pending, rather than becoming the parent of the entire product.
        if (isinstance(root,dict) and root.get("dialog") and before.get("page_key")==root.get("page_key") and
                not after.get("dialog") and changed_content and len(new_selection)==1 and new_selection[0].get("label")):
            add(after,None,new_selection[0]["label"],"page",event)
            continue
        root_nav=(control.get("nav_scope")=="global" and
                  (control.get("tag")=="a" or control.get("role") in ("link","menuitem","tab") or control.get("tag")=="button"))
        if "nav_scope" not in control: # compatibility with older Runner snapshots
            root_nav=control.get("region") in ("nav","navigation","aside","header") and control.get("tag")=="a"
        parent=None if root_nav else bk
        if control.get("role")=="tab" and bk in candidates:
            prior=candidates[bk]
            prior_control=(prior["evidence"].get("transition") or {}).get("control") or {}
            same_group=(not control.get("group_key") and not prior_control.get("group_key")) or (
                bool(control.get("group_key")) and control.get("group_key")==prior_control.get("group_key"))
            if prior_control.get("role")=="tab" and prior.get("parent_key") and same_group:
                parent=prior["parent_key"]
        changed_route=before.get("url")!=after.get("url")
        changed_semantic=(before.get("primary_headings",before.get("headings"))!=after.get("primary_headings",after.get("headings")) or before.get("title")!=after.get("title") or before.get("breadcrumbs")!=after.get("breadcrumbs") or before.get("active")!=after.get("active") or prior_selection!=new_selection)
        # Dialogs and pixel-only/no-semantic transitions are not auto-classified as modules.
        pending=after.get("dialog") or not (changed_route or changed_semantic) or not control
        # Same-URL non-navigation controls can alter content or open a state without a new page.
        # ARIA/landmark navigation is stronger evidence; everything else awaits review.
        if not changed_route and control.get("role") not in ("tab","link","menuitem") and not root_nav:
            pending=True
        # A custom navigation button is page evidence only when its group's selection
        # really moves to the clicked control AND visible content changes.
        inferred_group=control.get("inferred_nav_group")
        if inferred_group:
            old_selected=next((g.get("label") for g in prior_selection if g.get("group_key")==inferred_group),None)
            now_selected=next((g.get("label") for g in new_selection if g.get("group_key")==inferred_group),None)
            pending=pending or not (root_nav and changed_content and old_selected!=now_selected==control.get("label"))
        if after.get("dialog"):
            label=after.get("dialog_label") or control.get("label") or ""
            add(after,bk,label,"pending",event)
            continue
        label=control.get("label") if control.get("label") and (root_nav or control.get("role")=="tab") else ""
        if control.get("role")=="tab":
            label=re.sub(r"\s*[（(]\d+[）)]$","",label).strip()
        add(after,parent,label,"pending" if pending else "page",event)
    if not candidates and state.get("page_observation"):
        add(state["page_observation"],kind="pending")
    for c in candidates.values():
        c["evidence"]["observation_limits"]={"navigation_truncated":bool(state.get("navigation_truncated")),
            "control_scan_truncated":bool(state.get("control_scan_truncated")),"full_coverage_verified":False}
        if isinstance(state.get("source_snapshot"),dict):
            c["evidence"]["source_snapshot"]=state["source_snapshot"]
        event=c["evidence"].get("transition") or {}
        if event.get("sequence") is not None:
            c["evidence"]["network_context"]=[q for q in state.get("traffic",[]) if q.get("action_sequence")==event["sequence"]][:20]
    return list(candidates.values())

def _promote_observed_panel(project,node,parent):
    """Only called on explicit capture with observed distinct subview evidence.
    Keep the database ID and all linked assets, not a second directory entry."""
    if not parent or parent.kind!="page" or parent.project_id!=project.pk or parent.pk==node.pk:
        return
    if parent.path.startswith(node.path+"/"):raise ValueError("页面层级存在循环")
    old=node.path
    new=_path(parent,node.name)
    descendants=list(ProductModule.objects.select_for_update().filter(project=project,path__startswith=old+"/"))
    ids={node.pk,*[x.pk for x in descendants]}
    proposed={node.pk:new,**{x.pk:new+x.path[len(old):] for x in descendants}}
    if any(len(v)>120 for v in proposed.values()):raise ValueError("子模块路径超过长度限制")
    if ProductModule.objects.filter(project=project,path__in=proposed.values()).exclude(pk__in=ids).exists():
        raise ValueError("已确认的功能面板与现有目录重名，需先解决冲突")
    node.kind="page";node.parent=parent;node.path=new
    node.save(update_fields=["kind","parent","path","updated_at"])
    for d in descendants:
        d.path=proposed[d.pk];d.save(update_fields=["path","updated_at"])
    for model in _asset_models():
        for pk,path in proposed.items():model.objects.filter(project=project,module_node_id=pk).update(module=path)

@transaction.atomic
def save_candidates(project,candidates):
    Project.objects.select_for_update().get(pk=project.pk)
    saved={n.stable_key:n for n in ProductModule.objects.filter(project=project)}
    out=[]
    pending_root=None
    for c in candidates:
        key=c["stable_key"]
        legacy=c.get("evidence",{}).get("observation",{}).get("legacy_page_key")
        # Upgrade only an exact, previously captured v1 hash; preserve primary key and
        # all asset links. Never match by similar labels, route prefixes or historical counts.
        if key not in saved and c.get("kind")=="page" and isinstance(legacy,str) and _KEY.fullmatch(legacy):
            old=saved.get("page:"+legacy)
            if old is not None and old.stable_key=="page:"+legacy and old.kind=="page":
                old.stable_key=key
                old.save(update_fields=["stable_key","updated_at"])
                saved[key]=old
        if key in saved:
            n=saved[key]
            parent=saved.get(c.get("parent_key"))
            if n.kind=="pending" and c.get("kind")=="page" and c.get("evidence",{}).get("promotion_basis") in ("observed_distinct_panel_navigation","observed_distinct_panel_subview"):
                _promote_observed_panel(project,n,parent)
            # Keep user-managed parent/name and existing asset identity; append current observation.
            evidence={**n.evidence,"latest":c["evidence"],"alternate_parents":c["alternate_parents"]}
            n.evidence=evidence;n.save(update_fields=["evidence","updated_at"])
            out.append(n);continue
        parent=saved.get(c.get("parent_key"))
        if c["kind"]=="pending":
            if pending_root is None:
                pending_root=saved.get("system:pending")
                if pending_root is None:
                    path="待确认页面"
                    occupied=ProductModule.objects.filter(project=project,path=path).first()
                    if occupied:path="待确认页面（自动捕获）"
                    pending_root=ProductModule.objects.create(project=project,name=path,path=path,
                        kind="pending",stable_key="system:pending")
                    saved[pending_root.stable_key]=pending_root
            parent=pending_root
        name=_name(c["name"])
        path=_path(parent,name)
        if ProductModule.objects.filter(project=project,path=path).exists():
            name=name[:68]+" · "+key[-8:]
            path=_path(parent,name)
        n=ProductModule.objects.create(project=project,parent=parent,stable_key=key,kind=c["kind"],
            name=name,path=path,evidence={**c["evidence"],"alternate_parents":c["alternate_parents"]})
        saved[key]=n;out.append(n)
    return out

@csrf_exempt
def module_catalog_view(request,project_id):
    project=Project.objects.filter(pk=project_id).first()
    if not project:return _err("项目不存在",404)
    user=current_operator(request)
    if project.owner_id!=user.pk and not project.members.filter(user=user).exists():
        return _err("无项目访问权限",403)
    if request.method=="GET":
        return JsonResponse({"ok":True,"modules":[serialize(n) for n in ProductModule.objects.filter(project=project).order_by("path")]})
    if request.method!="POST":return _err("仅支持 GET / POST",405)
    if not can_write_project(user,project):return _err("无项目写权限",403)
    data=parse_body(request)
    if not isinstance(data,dict):return _err("无效请求")
    try:
        action=data.get("action","create")
        if action=="create":
            node=create_manual(project,data.get("name"),data.get("parent_id"),data.get("kind","manual"))
            return JsonResponse({"ok":True,"module":serialize(node)},status=201)
        if action=="create_path":
            raw=data.get("path")
            if not isinstance(raw,str) or len(raw)>120:return _err("模块路径超出限制")
            parts=[_name(x) for x in raw.split("/") if x.strip()]
            if not parts:return _err("模块路径不能为空")
            with transaction.atomic():
                parent=None
                for pos,part in enumerate(parts):
                    parent=create_manual(project,part,parent.pk if parent else None,data.get("kind","manual") if pos==len(parts)-1 else "manual")
            return JsonResponse({"ok":True,"module":serialize(parent)},status=201)
        if action=="rename":
            node=rename_module(project,data.get("id"),data.get("name"))
            return JsonResponse({"ok":True,"module":serialize(node)})
        if action in ("preview","capture"):
            from apps.elements.browser_sessions import browser_command
            result,status=browser_command(project.pk,user.pk,"latest",session_id=data.get("session_id",""))
            if status!=200:return JsonResponse(result,status=status)
            candidates=page_candidates(result["state"])
            if action=="preview":
                return JsonResponse({"ok":True,"candidates":candidates,"revision":result["state"]["revision"]})
            if data.get("revision")!=result["state"]["revision"]:
                return _err("浏览器快照已更新，请重新预览模块",409)
            if data.get("confirm") is not True:return _err("请明确确认保存页面模块")
            # Only the exact current observation is accepted; client cannot fabricate nodes.
            nodes=save_candidates(project,candidates)
            return JsonResponse({"ok":True,"modules":[serialize(n) for n in nodes]},status=201)
        return _err("未知操作")
    except (ValueError,TypeError) as exc:return _err(str(exc))
