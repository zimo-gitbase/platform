import json
from django.http import JsonResponse, StreamingHttpResponse
from apps.core.api import current_operator, can_write_project
from apps.projects.models import Project
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from apps.aimaster.context import clear_project_chat_history, list_project_sessions, load_project_chat_history
from apps.aimaster.harness import (
    append_user_message,
    cancel_session,
    get_active_project_session,
    get_session,
    issue_stream_ticket,
    start_master_session,
    stream_session_events,
    submit_auth_decision,
    verify_stream_ticket,
)


@csrf_exempt
@require_http_methods(["POST"])
def create_session_view(request):
    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except Exception:
        body = {}
    try:
        project_id = int(body.get("project_id") or 1)
    except (TypeError, ValueError):
        return JsonResponse({"ok":False,"error":"无效项目"},status=400)
    project=Project.objects.filter(pk=project_id).first()
    operator=current_operator(request)
    if not project or not can_write_project(operator,project):
        return JsonResponse({"ok":False,"error":"无项目操作权限"},status=403)
    goal = str(body.get("goal") or "你好，我想测试一个项目")
    auth_mode = str(body.get("auth_mode") or "step")
    chat_mode = bool(body.get("chat_mode", True))
    current_route = str(body.get("current_route") or "")
    sess = start_master_session(
        project_id=project_id,
        goal=goal,
        auth_mode=auth_mode,
        chat_mode=chat_mode,
        current_route=current_route,
        operator_id=operator.pk,
    )
    ticket = issue_stream_ticket(sess.session_id)
    return JsonResponse({"ok": True, "session_id": sess.session_id, "stream_ticket": ticket})


def _session_allowed(request, session_id):
    sess=get_session(session_id)
    if not sess:
        return False
    user=current_operator(request)
    project=Project.objects.filter(pk=sess.project_id).first()
    return bool(project and sess.operator_id == user.pk and can_write_project(user,project))


@csrf_exempt
@require_http_methods(["POST"])
def post_message_view(request, session_id: str):
    if not _session_allowed(request,session_id):
        return JsonResponse({"ok":False,"error":"无会话操作权限"},status=403)
    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except Exception:
        body = {}
    content = str(body.get("message") or body.get("content") or "").strip()
    current_route = str(body.get("current_route") or "")
    if not content:
        return JsonResponse({"ok": False, "error": "消息内容不能为空"}, status=400)
    ok = append_user_message(session_id, content, current_route=current_route)
    return JsonResponse({"ok": ok}, status=200 if ok else 404)


@require_http_methods(["GET"])
def stream_session_view(request, session_id: str):
    sess=get_session(session_id)
    if not sess or not Project.objects.filter(pk=sess.project_id).exists():
        return JsonResponse({"ok":False,"error":"项目已删除或会话不存在"},status=404)
    ticket = str(request.GET.get("ticket") or "").strip()
    is_authed = bool(getattr(getattr(request, "user", None), "is_authenticated", False))
    if ticket:
        if not verify_stream_ticket(session_id, ticket):
            return JsonResponse({"ok": False, "error": "SSE ticket 无效或已过期"}, status=403)
    elif not is_authed:
        return JsonResponse({"ok": False, "error": "缺少 SSE ticket 或登录态"}, status=401)
    elif not _session_allowed(request,session_id):
        return JsonResponse({"ok":False,"error":"无会话操作权限"}, status=403)
    try:
        since = int(request.GET.get("since") or 0)
    except Exception:
        since = 0
    resp = StreamingHttpResponse(
        stream_session_events(session_id, start_index=since),
        content_type="text/event-stream; charset=utf-8",
    )
    resp["Cache-Control"] = "no-cache"
    resp["X-Accel-Buffering"] = "no"
    return resp


@csrf_exempt
@require_http_methods(["POST"])
def authorize_session_view(request, session_id: str):
    if not _session_allowed(request,session_id):
        return JsonResponse({"ok":False,"error":"无会话操作权限"},status=403)
    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except Exception:
        body = {}
    decision = str(body.get("decision") or "deny")
    ok = submit_auth_decision(session_id, decision)
    return JsonResponse({"ok": ok}, status=200 if ok else 404)


@csrf_exempt
@require_http_methods(["POST"])
def cancel_session_view(request, session_id: str):
    if not _session_allowed(request,session_id):
        return JsonResponse({"ok":False,"error":"无会话操作权限"},status=403)
    ok = cancel_session(session_id)
    return JsonResponse({"ok": ok}, status=200 if ok else 404)


def _paginate_events(all_events: list[dict], limit: int, before: int | None) -> tuple[list[dict], int, int, bool]:
    total = len(all_events)
    end = total if before is None else max(0, min(before, total))
    start = max(0, end - limit)
    return all_events[start:end], start, total, start > 0


@csrf_exempt
@require_http_methods(["GET", "DELETE"])
def project_history_view(request, project_id: int):
    if request.method == "DELETE":
        clear_project_chat_history(project_id)
        return JsonResponse({"ok": True})
    req_sid = str(request.GET.get("session_id") or "").strip()
    try:
        limit = max(10, min(int(request.GET.get("limit") or 50), 200))
    except Exception:
        limit = 50
    before_raw = request.GET.get("before")
    before: int | None = None
    if before_raw is not None and str(before_raw).strip() != "":
        try:
            before = int(before_raw)
        except Exception:
            before = None

    if not req_sid:
        live = get_active_project_session(project_id)
        if live is not None:
            with live.cond:
                durable = [
                    e for e in (list(live.prior_events) + list(live.events))
                    if e.get("type") not in ("thinking_delta", "assistant_delta", "status")
                ]
                offset = len(live.events)
                running = live.turn_running
            page, start_idx, total, has_more = _paginate_events(durable, limit, before)
            return JsonResponse({
                "ok": True,
                "session_id": live.session_id,
                "active": True,
                "turn_running": running,
                "event_offset": offset,
                "stream_ticket": issue_stream_ticket(live.session_id),
                "latest_plan": live.latest_plan,
                "events": page,
                "start_index": start_idx,
                "total_events": total,
                "has_more": has_more,
            })
    saved = load_project_chat_history(project_id, session_id=req_sid) or {}
    sid = str(saved.get("session_id") or "")
    active_sess = get_session(sid) if sid else None
    is_active = bool(active_sess and not active_sess.finished and not active_sess.cancelled)
    all_saved = saved.get("events") or []
    page, start_idx, total, has_more = _paginate_events(all_saved, limit, before)
    return JsonResponse({
        "ok": True,
        "session_id": sid if is_active else "",
        "active": is_active,
        "turn_running": bool(active_sess.turn_running) if is_active and active_sess else False,
        "event_offset": len(active_sess.events) if is_active and active_sess else 0,
        "stream_ticket": issue_stream_ticket(sid) if is_active else "",
        "latest_plan": (active_sess.latest_plan if is_active and active_sess else None) or saved.get("latest_plan") or [],
        "events": page,
        "start_index": start_idx,
        "total_events": total,
        "has_more": has_more,
    })


@require_http_methods(["GET"])
def project_sessions_view(_request, project_id: int):
    sessions = list_project_sessions(project_id)
    return JsonResponse({"ok": True, "sessions": sessions})


@csrf_exempt
@require_http_methods(["POST"])
def rollback_file_view(request):
    from apps.aimaster.tools import rollback_file_edit

    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except Exception:
        body = {}
    snapshot_id = str(body.get("snapshot_id") or "").strip()
    if not snapshot_id:
        return JsonResponse({"ok": False, "error": "缺少 snapshot_id"}, status=400)
    res = rollback_file_edit(snapshot_id)
    return JsonResponse(res, status=200 if res.get("ok") else 404)
