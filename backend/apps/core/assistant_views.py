from django.shortcuts import get_object_or_404
from apps.core.api import ok, parse_body, current_operator
from apps.projects.models import Project
from . import assistant


def assistant_chat_view(request):
    if request.method != "POST":
        raise ValueError("仅支持 POST")
    data = parse_body(request)
    project_id = data.get("project_id")
    if not project_id:
        raise ValueError("需要 project_id（助手按当前项目隔离数据）")
    question = (data.get("question") or "").strip()
    if not question:
        raise ValueError("需要 question")
    project = get_object_or_404(Project, id=project_id)
    result = assistant.ask(project, question, history=data.get("history") or [],
                       user=current_operator(request))
    return ok(result)
