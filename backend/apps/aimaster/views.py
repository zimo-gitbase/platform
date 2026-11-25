import json
from django.http import JsonResponse, StreamingHttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from apps.aimaster.harness import start_master_session, stream_session_events, submit_auth_decision


@csrf_exempt
@require_http_methods(["POST"])
def create_session_view(request):
    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except Exception:
        body = {}
    project_id = int(body.get("project_id") or 1)
    goal = str(body.get("goal") or "对当前项目执行深度测试")
    auth_mode = str(body.get("auth_mode") or "step")
    sess = start_master_session(project_id=project_id, goal=goal, auth_mode=auth_mode)
    return JsonResponse({"ok": True, "session_id": sess.session_id})


@require_http_methods(["GET"])
def stream_session_view(_request, session_id: str):
    resp = StreamingHttpResponse(stream_session_events(session_id), content_type="text/event-stream; charset=utf-8")
    resp["Cache-Control"] = "no-cache"
    resp["X-Accel-Buffering"] = "no"
    return resp


@csrf_exempt
@require_http_methods(["POST"])
def authorize_session_view(request, session_id: str):
    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except Exception:
        body = {}
    decision = str(body.get("decision") or "deny")
    ok = submit_auth_decision(session_id, decision)
    return JsonResponse({"ok": ok}, status=200 if ok else 404)
