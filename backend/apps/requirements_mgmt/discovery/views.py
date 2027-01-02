"""Owner-scoped command surface shared by the web UI and CLI."""
import logging

from django.contrib.auth import get_user_model
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt

from apps.core.api import can_write_project, current_operator, parse_body
from apps.elements.browser_sessions import browser_command
from apps.projects.models import Project

from .sources import SourceIndex

logger = logging.getLogger(__name__)


def discovery_command(project_id, operator_id, command, payload):
    user = get_user_model().objects.filter(pk=operator_id).first()
    project = Project.objects.filter(pk=project_id).first()
    if not user or not project or not can_write_project(user, project):
        return {"ok": False, "error": "无项目操作权限"}, 403
    if not isinstance(payload, dict):
        return {"ok": False, "error": "无效的请求参数"}, 400
    if command == "sources":
        sources = project.code_sources.filter(enabled=True).values("id", "name", "role", "source_type")
        return {"ok": True, "sources": list(sources)}, 200
    if command not in ("trace","atomic-preview","atomic-save"):
        return {"ok": False, "error": "未知证据操作"}, 404
    # The evidence parsers contain native, platform-dependent extensions. Do
    # not import them while Django loads its URL configuration (including
    # migrate/check). A partially upgraded local venv must not take down
    # project listing, test management or other unrelated APIs.
    try:
        from .trace import link_actions
        from .atomic import atomic_candidates, save_reviewed
    except (ImportError, OSError, ValueError, TypeError):
        logger.exception("Requirement discovery parser dependencies unavailable")
        return {
            "ok": False, "code": "discovery_dependencies_unavailable",
            "error": "源码证据分析依赖缺失或版本不兼容；请在项目根目录运行 sh start-dev.sh，"
                     "或使用后端当前 Python 环境执行 python -m pip install -r requirements.txt 后重启。",
            "assertion_result": "not_checked",
        }, 503
    result, status = browser_command(project.pk, user.pk, "latest", session_id=payload.get("session_id", ""))
    if status != 200:
        return result, status
    state = result["state"]
    if type(payload.get("revision")) is not int or payload["revision"] != state["revision"]:
        return {"ok": False, "error": "浏览器快照已更新，请重新读取证据"}, 409
    try:
        ids = payload.get("source_ids", [])
        preview = (state.get("source_snapshot") or {}).get("source_id")
        if preview and isinstance(ids, list) and preview not in ids:
            ids = [preview, *ids]
        index = SourceIndex.for_project(project, ids)
        trace=link_actions(index,state)
        if command=="trace":
            return {"ok":True,**trace},200
        report=atomic_candidates(project,state,trace,payload.get("technical_module_id"))
        if command=="atomic-preview":
            return {"ok":True,**report},200
        if payload.get("confirm") is not True:
            return {"ok":False,"error":"需明确确认选中的候选需求后入库"},403
        if payload.get("fingerprint")!=report["fingerprint"]:
            return {"ok":False,"error":"源码、页面或候选需求已变化，请重新预览"},409
        # Re-read session revision immediately before committing, so a concurrent
        # browser action cannot silently turn a stale decision into a write.
        live,code=browser_command(project.pk,user.pk,"latest",session_id=payload.get("session_id",""))
        if code!=200:return live,code
        if live.get("state",{}).get("revision")!=state["revision"]:
            return {"ok":False,"error":"快照已更新，请重新预览"},409
        return {"ok":True,**save_reviewed(project,user,report,payload.get("selected"))},200
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}, 400


@csrf_exempt
def discovery_view(request, project_id, command):
    if request.method != "POST":
        return JsonResponse({"ok": False, "error": "仅支持 POST"}, status=405)
    result, status = discovery_command(project_id, current_operator(request).pk, command, parse_body(request))
    response = JsonResponse(result, status=status, json_dumps_params={"ensure_ascii": False})
    response["Cache-Control"] = "no-store"
    return response
