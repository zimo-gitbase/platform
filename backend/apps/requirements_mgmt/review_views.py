from django.db import IntegrityError, OperationalError
from django.shortcuts import get_object_or_404
from django.views.decorators.csrf import csrf_exempt

from apps.core.api import can_write_project, current_operator, fail, ok, parse_body
from apps.projects.models import Project
from . import behavior_review as reviews
from . import review_assets
from .models import BehaviorReview, RequirementVersion


@csrf_exempt
def workbench(request, project_id, point_id=None, action=None):
    project = get_object_or_404(Project, pk=project_id)
    user = current_operator(request)
    if user.pk != project.owner_id and not project.members.filter(user=user).exists():
        return fail("无权查看此项目证据", status=403)
    qs = BehaviorReview.objects.filter(project=project).select_related("reviewed_by", "requirement_version")
    point = get_object_or_404(qs.select_related("study"), pk=point_id) if point_id else None
    if action == "assets" and request.method == "GET":
        try:
            offset = max(0, int(request.GET.get("offset", 0)))
            return ok(review_assets.asset_list(project, request.GET.get("kind", "api"), offset))
        except (TypeError, ValueError, OverflowError) as exc:
            return fail(str(exc))
    if request.method == "GET" and action is None:
        if point:
            return ok(reviews.review_data(point))
        return ok({"points": [{"id": p.pk, "title": p.title, "key": p.scenario_key,
                               "classification": reviews.assessment(p.observations)["classification"],
                               "published": bool(p.published_at)} for p in qs.order_by("-updated_at")]})
    if request.method != "POST":
        return fail("仅支持所列操作", status=405)
    if not can_write_project(user, project):
        return fail("无项目写权限", status=403)
    data = parse_body(request)
    if not isinstance(data, dict):
        return fail("请求体必须是 JSON 对象")
    try:
        if point is None and action is None:
            scenarios = data.get("scenarios")
            if "requirement_id" in data:
                if type(data["requirement_id"]) is not int or type(data.get("version")) is not int:
                    return fail("需要来源需求和版本号")
                version = get_object_or_404(RequirementVersion, requirement__project=project,
                                            requirement_id=data["requirement_id"], version_no=data["version"])
                prior = qs.filter(requirement_version=version).order_by("-published_at", "-pk").first()
                if prior:
                    return ok({"ids": [prior.pk]})
                scenarios = [reviews.from_requirement(version)]
            if "asset_type" in data:
                if type(data.get("asset_id")) is not int:
                    return fail("项目资产 ID 无效")
                scenarios = [review_assets.from_asset(project, data["asset_type"], data["asset_id"])]
            points = reviews.ingest(project, scenarios)
            return ok({"ids": [p.id for p in points]})
        if point is None:
            return fail("不支持该操作", status=405)
        if point.study_id and point.study.adapter == "orders" and action != "questions":
            return fail("请进入流程验证统一复核和发布", status=409)
        if action == "questions":
            return ok(reviews.suggest_questions(point))
        if action == "publish":
            if point.published_at and data.get("revision") in (point.revision, point.revision - 1):
                return ok(reviews.review_data(point))
            point = reviews.publish(project, point.id, data.get("revision"), user)
        elif action is None:
            point = reviews.save_draft(project, point.id, data.get("revision"), data.get("decision"))
        else:
            return fail("未知复核操作", status=404)
        return ok(reviews.review_data(point))
    except reviews.ReviewConflict as exc:
        return fail(str(exc), status=409)
    except ValueError as exc:
        return fail(str(exc))
    except IntegrityError:
        return fail("写入存在冲突，请刷新后核对场景或版本", status=409)
    except OperationalError as exc:
        if "database is locked" in str(exc).lower():
            return fail("另一项写入正在进行，请刷新后重试", status=409)
        raise
