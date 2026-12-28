"""Project-scoped workflow API. No URL, SQL or executable code accepted for live exploration."""
from django.db import OperationalError, IntegrityError
from django.shortcuts import get_object_or_404
from django.views.decorators.csrf import csrf_exempt

from apps.core.api import ok, fail, current_operator, can_write_project, parse_body
from apps.projects.models import Project
from apps.requirements_mgmt.behavior_review import ReviewConflict
from . import analysis, probe, services
from .exploration import browser, search
from .forms import driver
from .recovery import driver as recovery
from .crossmodule import driver as ticket_driver


def capture():
    try:
        return probe.explore()
    except probe.Unavailable:
        raise
    except Exception as exc:
        raise probe.Unavailable("订单样例采集未完成，请检查 Playwright、Chromium 和本地回环服务") from exc


def run_walk(fn, *args):
    try:
        return fn(*args)
    except browser.NotReproducible as exc:
        raise ReviewConflict(str(exc)) from exc
    except (ValueError, IntegrityError, OperationalError, probe.Unavailable):
        raise
    except Exception as exc:
        raise probe.Unavailable("浏览器探索未完成，请检查本地应用、Chromium 和操作超时") from exc


@csrf_exempt
def flow_view(request, project_id, study_id=None, action=None, campaign_id=None):
    project = get_object_or_404(Project, pk=project_id)
    user = current_operator(request)
    if user.pk != project.owner_id and not project.members.filter(user=user).exists():
        return fail("无权查看此项目流程", status=403)
    studies = project.flow_studies
    study = get_object_or_404(studies, pk=study_id) if study_id else None
    campaign = get_object_or_404(study.campaigns, pk=campaign_id) if campaign_id else None
    if request.method == "GET" and not action:
        if campaign:
            return ok(services.experiment_data(campaign))
        if study:
            return ok(services.detail(study))
        return ok({"studies":list(studies.order_by("-pk").values("id","adapter","created_at","published_at"))})
    if request.method != "POST":
        return fail("不支持该方法", status=405)
    if not can_write_project(user, project):
        return fail("无项目写权限", status=403)
    data = parse_body(request)
    if not isinstance(data,dict):
        return fail("需要 JSON 对象")
    try:
        if not study:
            meta = None
            if data == {"adapter":"orders"}:
                traces = capture()
            elif data == {"adapter":recovery.ADAPTER}:
                traces = run_walk(recovery.explore)
            elif set(data)=={"adapter","limit"} and data["adapter"]==driver.ADAPTER:
                traces,meta = run_walk(driver.explore,data["limit"])
            elif set(data)=={"adapter","limit"} and data["adapter"]==ticket_driver.ADAPTER:
                traces,meta = run_walk(ticket_driver.explore,data["limit"])
            elif set(data) == {"adapter","depth","limit"}:
                traces,meta = run_walk(search.explore,data["adapter"],data["depth"],data["limit"])
            elif set(data) == {"adapter","traces"} and data["adapter"] == "import":
                traces = analysis.import_traces(data["traces"])
            else:
                return fail("请选择已注册的隔离应用或上传脱敏流程")
            study = services.create(project,user,traces,data["adapter"],meta)
        elif action in ("challenge","window"):
            if set(data)!={"revision","spec"}:
                return fail("请选择比较字段和当前版本")
            services.challenge(study,data["revision"],data["spec"],temporal=action=="window")
        elif action == "hypothesis":
            if set(data) != {"index"}:
                return fail("只能选择已记录的控件")
            return ok({"id":services.hypothesis(study,data["index"]).pk})
        elif action == "expand":
            if set(data) != {"revision","index"}:
                return fail("只能选择已记录的路径缺口")
            run_walk(services.expand,study,data["revision"],data["index"])
        elif action == "draft":
            services.save(study, data.get("revision"), data.get("draft"))
        elif action == "publish":
            services.publish(study, data.get("revision"), user)
        elif action == "campaign":
            services.frozen_suite(study)
            return ok(services.experiment_data(study.campaigns.create(created_by=user)),status=201)
        elif campaign:
            services.run_variant(study, campaign, data.get("revision"), data.get("build"))
            return ok(services.experiment_data(campaign))
        else:
            return fail("未知流程操作")
        return ok(services.detail(study))
    except ReviewConflict as exc:
        return fail(str(exc), status=409)
    except IntegrityError:
        return fail("数据已更新或发生冲突，请刷新后核对版本", status=409)
    except ValueError as exc:
        return fail(str(exc))
    except probe.Unavailable as exc:
        return fail(str(exc), status=503)
    except OperationalError as exc:
        if "locked" in str(exc).lower():
            return fail("正在写入其他任务，请稍后重试",status=409)
        raise
