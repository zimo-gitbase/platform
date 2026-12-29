"""Owner-scoped command surface shared by the web UI and CLI."""
from django.contrib.auth import get_user_model
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt

from apps.core.api import can_write_project, current_operator, parse_body
from apps.elements.browser_sessions import browser_command
from apps.projects.models import Project

from .sources import SourceIndex
from .trace import link_actions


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
    if command != "trace":
        return {"ok": False, "error": "未知证据操作"}, 404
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
        return {"ok": True, **link_actions(index, state)}, 200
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
