from django.shortcuts import get_object_or_404
from django.views.decorators.csrf import csrf_exempt
from apps.core.api import ok, fail, parse_body, current_operator, can_write_project
from apps.projects.models import Project
from apps.testcases.models import TestCase
from .models import TestPlan, ExecutionRun, ExecutionResult
from . import services


def _check_execution(request, project, data, isolated, journey=False):
    # Preserve the existing single-user development mode for legacy cases.
    if (isolated or journey or request.user.is_authenticated) and not can_write_project(current_operator(request), project):
        return fail("无项目执行权限", status=403)
    if journey:
        target = data.get("base_url") or "lab://observed"
        if not isinstance(target,str) or target not in services.checks.TARGETS:
            return fail("请选择探索时的隔离版本或修正版")
        data["base_url"] = target
    elif isolated:
        from apps.flow_lab.order_fixture import BUILDS
        target = data.get("base_url") or "order://reference"
        if target not in ["order://" + build for build in BUILDS]:
            return fail("请选择内置隔离订单版本")
        data["base_url"] = target

@csrf_exempt
def run_testcase_view(request, case_id: int):
    """执行一条用例的当前代码版本；失败自动建 BUG 并挂钩（免审批）。"""
    if request.method != "POST":
        return fail("仅支持 POST", status=405)
    case = get_object_or_404(TestCase, id=case_id)
    data = parse_body(request)
    if not isinstance(data, dict) or not isinstance(data.get("base_url", ""), str):
        return fail("请输入有效的执行参数")
    platforms = [t.split(":", 1)[1] for t in (case.tags or []) if t.startswith("platform:")]
    unsupported = [p for p in platforms if p not in ("web", "api")]
    if unsupported:
        from .drivers import driver_for
        ready = [p for p in unsupported if (driver_for(p) and driver_for(p).available()[0])]
        if ready:
            return fail(f"这是{'、'.join(ready)}平台用例，请使用 /api/testcases/{case_id}/run-platform 执行", status=409)
        return fail(f"平台未适配：{'、'.join(unsupported)}。没有可用执行驱动，不会伪造执行结果；"
                    "可在「环境准备」页查看缺什么与安装命令", status=409)
    artifact = case.code_artifacts.first()
    if artifact is None:
        return fail("该用例尚未生成代码，请先一键生成代码", status=409)
    from .plans import pending_review
    if pending_review(case):
        return fail(pending_review(case), status=409)
    current = artifact.versions.filter(version_no=artifact.current_version).first()
    if not current or current.based_on_testcase_version != case.current_version:
        return fail("代码与当前用例版本不一致，请重新生成代码", status=409)
    from .reviewed_replay import binding, run_bound
    case_version = case.versions.filter(version_no=case.current_version).first()
    bound = binding(case, case_version, current.content)
    error = _check_execution(request, case.project, data, bool(bound and bound.mode == "flow"),
                             bool(bound and bound.mode == "journey"))
    if error is not None:
        return error
    operator = current_operator(request)
    plan, _ = TestPlan.objects.get_or_create(project=case.project, name="即时执行",
                                             defaults={"snapshot": {}})
    from .flaky import execution_scope, flaky_versions
    from apps.core.tracing import trace_span
    scope = execution_scope(data.get("base_url", ""))
    is_flaky = (case.id, case.current_version, artifact.current_version) in flaky_versions(case.project, scope)
    run = ExecutionRun.objects.create(plan=plan, status="running",
                                      environment=data.get("environment", "test"))
    try:
        with trace_span("execution.run", {"case_id": case.id, "project_id": case.project_id}):
            target = data.get("base_url", "")
            outcome = run_bound(case, bound, current.content, artifact.language, target,
                                lambda: services.run_artifact_code(artifact, current.content, base_url=target))
        from .plans import requirement_refs
        req_refs = requirement_refs(case, case.current_version)
        from .evaluation import record_result
        result = record_result(run=run, case=case, case_version=case.current_version,
                               code_version=artifact.current_version, refs=req_refs, scope=scope,
                               outcome=outcome, log=data.get("log"), loaded_version=case_version)
        attribution = result.attribution
    except Exception:
        run.status = "error"
        run.save(update_fields=["status"])
        raise
    run.status = "finished"
    run.save(update_fields=["status"])
    data_checks = (result.evidence or {}).get("data_checks") or []
    payload = {"result_id": result.id, "status": result.status,
               "testcase_version": case.current_version, "code_version": artifact.current_version,
               "engine": outcome.get("engine", "pytest"), "flaky": is_flaky,
               "requirement_refs": req_refs, "auto_provisioned": bool(outcome.get("auto_provisioned")),
               "data_checks": [{"table": c.get("table"), "passed": c.get("passed"),
                                "row_count": c.get("row_count"), "error": c.get("error")} for c in data_checks]}
    if result.evidence.get("flows"):
        payload["flow"] = next(iter(result.evidence["flows"].values()))
    if result.status == "skipped":
        payload["reason"] = result.evidence["output"][:500]
    if result.status == "failed" and is_flaky:
        payload["flaky_note"] = "该用例历史结果存在翻转（flaky），本次失败已隔离：不自动建 BUG，结果照实记录"
    env_failure = bool(attribution and attribution.get("category") == "environment")
    if env_failure:
        payload["attribution"] = attribution
        payload["environment_note"] = "环境类失败，未自动建 BUG：" + attribution.get("reason", "")
    if result.status == "failed" and not is_flaky and not env_failure:
        from apps.defects.services import create_defect_from_failure
        defect, created, fp = create_defect_from_failure(
            project=case.project, testcase=case, execution_result=result,
            title=f"用例 {case.code}《{case.title}》执行失败",
            description=result.evidence["output"][:2000], user=operator)
        payload["defect"] = {"id": defect.id, "code": defect.code, "created": created, "fingerprint": fp}
    return ok(payload)


@csrf_exempt
def log_check_view(request, project_id: int):
    """日志断言：POST {path, patterns[]}，在服务日志尾部找证据。"""
    from apps.projects.models import Project
    project = get_object_or_404(Project, id=project_id)
    if request.method != "POST":
        return fail("仅支持 POST", status=405)
    data = parse_body(request)
    patterns = data.get("patterns") or []
    if not isinstance(patterns, list):
        return fail("patterns 必须是数组", status=400)
    from .logcheck import allowed_log_path, check_log
    path = str(data.get("path") or "")
    if not allowed_log_path(project, path):
        return fail("日志路径不在允许范围（项目代码目录或 PLATFORM_LOG_DIRS）", status=400)
    try:
        out = check_log(path, patterns)
    except ValueError as exc:
        return fail(str(exc), status=400)
    out["project_id"] = project.id
    return ok(out)


DEVICE_FAILURE_RETRIES = 2  # 设备类失败（连接错误/会话创建失败/超时）自动重试上限，每次重新租设备


def _truthy(value) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def _merge_device_config(config: dict, device, platform: str) -> dict:
    """把设备池里设备的 appium_url / capabilities 合并进执行配置。

    设备的 capabilities 为准（真实机器自己说了算：platformName/deviceName/udid），
    配置里的 capabilities 作为补充默认值；steps/timeout 等其余键原样保留。
    """
    from . import devices as devices_mod
    caps = {**dict(config.get("capabilities") or {}), **dict(device.capabilities or {})}
    merged = {**config, "appium_url": device.appium_url,
              "driver": config.get("driver") or "appium",
              "platform": config.get("platform") or device.platform or platform,
              "capabilities": caps}
    merged["device"] = devices_mod.device_dict(device)
    return merged


@csrf_exempt
def run_platform_view(request, case_id: int):
    """桌面/移动平台执行：需要 platform_run 配置 + 驱动可用；无驱动/设备明确报错。

    use_pool=true（config 或 body 均可）时走 Appium 设备池：先租设备 → 合并
    appium_url/capabilities → 执行 → 结束后释放。失败若属设备类（连接错误/会话创建失败/超时）
    标记 category=device 并自动重试最多 2 次（每次重新租设备），仍失败才建 BUG。
    证据里记录 device_id/device_name/retry_count。
    """
    if request.method != "POST":
        return fail("仅支持 POST", status=405)
    case = get_object_or_404(TestCase, id=case_id)
    data = parse_body(request)
    platforms = [t.split(":", 1)[1] for t in (case.tags or []) if t.startswith("platform:")]
    platform = str(data.get("platform") or "").strip() or (platforms[0] if platforms else "")
    if not platform and case.kind == "app":
        # App 用例经常由 AI/导入生成为 kind=app，但没有补 platform:* 标签；
        # 此时按标签里的 android/ios 推断，避免 UI 选了「平台执行」却被 400 拦住。
        lowered = {str(t).strip().lower() for t in (case.tags or [])}
        if "ios" in lowered or any("ios" in t for t in lowered):
            platform = "ios"
        elif "android" in lowered or any("android" in t for t in lowered):
            platform = "android"
    if not platform:
        return fail("无法确定平台：请传 platform 或给用例打 platform:* 标签", status=400)
    version = case.versions.filter(version_no=case.current_version).first()
    raw_config = dict(data.get("platform_run")
                      or ((version.test_data or {}).get("platform_run") if version else None) or {})
    use_pool = _truthy(data.get("use_pool")) or _truthy(raw_config.get("use_pool"))
    if not raw_config and not use_pool:
        return fail("缺少 platform_run 配置（steps），无法执行", status=409)

    from . import devices as devices_mod
    device = None
    used = []            # 每次尝试实际用的设备（证据/retry 计数用）
    retry_count = 0
    attempts = 0
    outcome = {}
    category = None
    run = None
    release_ok = True    # 设备类失败释放为 offline，别再把任务派给坏设备

    def _config_for(dev):
        return _merge_device_config(raw_config, dev, platform) if dev is not None else dict(raw_config)

    try:
        if use_pool:
            device = devices_mod.lease(case.project, platform)
            if device is None:
                return fail(f"设备池无空闲设备（platform={platform}）：请先在设备池注册设备或释放占用；"
                            "不会伪造执行结果", status=409)
        config = _config_for(device)
        use_appium = bool(config.get("appium_url") or config.get("driver") == "appium")
        from .appium import AppiumDriver, classify_failure
        if use_appium:
            driver = AppiumDriver()
        else:
            from .drivers import driver_for
            driver = driver_for(platform)
            if driver is None:
                return fail(f"平台 {platform} 没有执行驱动", status=409)
        available, reason = driver.available(config) if use_appium else driver.available()
        if not available:
            if device is not None:
                release_ok = False
                devices_mod.release(device, ok=False)
                device = None
            if use_appium:
                return fail(f"Appium 不可用：{reason}。不会伪造执行结果；"
                            "可在「环境准备」页填地址并测连通", status=409)
            return fail(f"{platform} 驱动不可用：{reason}。不会伪造执行结果；"
                        "可在「环境准备」页查看安装命令与复检", status=409)

        plan, _ = TestPlan.objects.get_or_create(project=case.project, name="即时执行", defaults={"snapshot": {}})
        run = ExecutionRun.objects.create(plan=plan, status="running",
                                          environment=data.get("environment", "test"))
        if use_appium:
            config = {**config, "platform": config.get("platform") or platform}
        while True:
            attempts += 1
            used.append(device)
            outcome = driver.run(case, config, run.id)
            category = None if outcome.get("passed") else (classify_failure(outcome) if use_appium else None)
            can_retry = (category == "device" and use_appium and use_pool
                         and retry_count < DEVICE_FAILURE_RETRIES)
            if not can_retry:
                break
            if device is not None:  # 设备类失败：坏设备先下线，再重新租一台
                devices_mod.release(device, ok=False)
                device = None
            next_device = devices_mod.lease(case.project, platform)
            if next_device is None and used and used[-1] is not None:
                # 池里没有别的空闲设备：同一台设备再试一次（仍是设备类重试，不换设备）
                devices_mod.release(used[-1], ok=True)
                next_device = devices_mod.lease(case.project, platform)
            if next_device is None:  # 池里彻底没设备了：不空转，直接按失败收尾
                break
            device = next_device
            retry_count += 1
            config = _config_for(device)
            config = {**config, "platform": config.get("platform") or platform}
        if category == "device":
            release_ok = False

        evidence = dict(outcome.get("evidence") or {})
        if use_pool:
            ids = [d.id for d in used if d is not None]
            last = used[-1] if used and used[-1] is not None else device
            evidence.update({"device_pool": True,
                             "device_id": last.id if last is not None else None,
                             "device_name": last.name if last is not None else "",
                             "device_ids": ids,
                             "retry_count": retry_count,
                             "attempts": attempts})
        attribution = {}
        if not outcome.get("passed"):
            if category == "device":
                errors = [str(e) for e in ((outcome.get("evidence") or {}).get("errors") or [])][:3]
                attribution = {"category": "device", "confidence": 0.8,
                               "reason": "设备/Appium 侧失败：" + ("；".join(errors)[:300]
                                                                  or "连接错误/会话创建失败/超时"),
                               "action": "检查设备在线状态与 Appium 服务，恢复后重跑（设备类失败不记产品缺陷根因）"}
            else:
                attribution = {"category": "product", "confidence": 0.7,
                               "reason": "平台自动化断言失败",
                               "action": "查看截图与步骤输出后修复"}
        result = ExecutionResult.objects.create(
            run=run, testcase=case, testcase_version=case.current_version,
            requirement_refs=[{"code": l.requirement.code, "version": l.requirement_version}
                              for l in case.requirement_links.select_related("requirement").all()],
            status="passed" if outcome.get("passed") else "failed",
            evidence=evidence, attribution=attribution)
        run.status = "finished"
        run.save(update_fields=["status"])
        payload = {"result_id": result.id, "status": result.status, "engine": outcome.get("engine"),
                   "platform": platform, "output": (outcome.get("output") or "")[:2000],
                   "screenshots": (outcome.get("evidence") or {}).get("screenshots")}
        if use_pool:
            payload.update({"device_id": evidence.get("device_id"),
                            "device_name": evidence.get("device_name"),
                            "retry_count": retry_count, "attempts": attempts})
            if retry_count:
                payload["retry_note"] = (f"设备类失败自动重试 {retry_count} 次（每次重新租设备）"
                                         + ("后仍失败" if result.status == "failed" else "后通过"))
        if result.status == "failed":
            from apps.defects.services import create_defect_from_failure
            defect, created, fp = create_defect_from_failure(
                project=case.project, testcase=case, execution_result=result,
                title=f"用例 {case.code}《{case.title}》平台执行失败",
                description=(outcome.get("output") or "")[:2000], user=current_operator(request))
            payload["defect"] = {"id": defect.id, "code": defect.code, "created": created}
        return ok(payload)
    finally:
        if run is not None and run.status == "running":
            run.status = "finished"
            run.save(update_fields=["status"])
        if device is not None:  # 正常/异常/提前返回都要把设备交还池子
            devices_mod.release(device, ok=release_ok)


@csrf_exempt
def project_devices_view(request, project_id: int):
    """设备池端点：GET 列表 / POST 注册。

    权限：当前只要求登录（TokenAuthMiddleware），未登录的本地开发请求落到 Owner；
    后续收紧到项目成员（owner/admin/tester）才能注册/释放——先按「简单实现」跑通。
    """
    project = get_object_or_404(Project, id=project_id)
    from . import devices as devices_mod
    if request.method == "GET":
        rows = [devices_mod.device_dict(d) for d in devices_mod.list_for_project(project)]
        return ok({"devices": rows, "lease_seconds": devices_mod.LEASE_SECONDS})
    if request.method != "POST":
        return fail("仅支持 GET/POST", status=405)
    data = parse_body(request)
    try:
        device = devices_mod.register(project, data.get("name"), data.get("appium_url"),
                                      data.get("platform"), data.get("capabilities") or {},
                                      created_by=current_operator(request))
    except ValueError as exc:
        return fail(str(exc), status=400)
    return ok({"device": devices_mod.device_dict(device)}, status=201)


@csrf_exempt
def device_heartbeat_view(request, device_id: int):
    """设备心跳：刷新 last_seen 并做一次 /status 健康检查；检查不过就置 offline（不伪造成可用）。"""
    if request.method != "POST":
        return fail("仅支持 POST", status=405)
    from . import devices as devices_mod
    from .models import AppiumDevice
    device = get_object_or_404(AppiumDevice, id=device_id)
    healthy, reason = devices_mod.health(device)
    if not healthy and device.status != "busy":
        devices_mod.release(device, ok=False)
    return ok({"device": devices_mod.device_dict(device), "healthy": healthy, "reason": reason})


@csrf_exempt
def device_release_view(request, device_id: int):
    """交还设备：body {"ok": false} 表示设备类失败，置 offline 而不是回池子。"""
    if request.method != "POST":
        return fail("仅支持 POST", status=405)
    from . import devices as devices_mod
    from .models import AppiumDevice
    device = get_object_or_404(AppiumDevice, id=device_id)
    data = parse_body(request)
    ok_flag = data.get("ok", True)
    devices_mod.release(device, ok=bool(ok_flag) if not isinstance(ok_flag, str) else _truthy(ok_flag))
    return ok({"device": devices_mod.device_dict(device)})


@csrf_exempt
def run_concurrent_view(request, case_id: int):
    """并发/幂等探测：同一接口并发 N 次，返回状态分布与响应差异。"""
    if request.method != "POST":
        return fail("仅支持 POST", status=405)
    case = get_object_or_404(TestCase, id=case_id)
    data = parse_body(request)
    base_url = (data.get("base_url") or "").strip()
    if not base_url:
        return fail("base_url 必填", status=400)
    from .concurrency import run_concurrent
    try:
        n = int(data.get("n") or 5)
    except (TypeError, ValueError):
        return fail("n 必须是整数", status=400)
    try:
        out = run_concurrent(case, base_url, n=n)
    except ValueError as exc:
        return fail(str(exc), status=409)
    return ok(out)


@csrf_exempt
def ai_attribute_view(request, result_id: int):
    """POST：对一条失败结果做 AI 归因（规则兜底），写回 attribution。"""
    if request.method != "POST":
        return fail("仅支持 POST", status=405)
    result = get_object_or_404(ExecutionResult, id=result_id)
    from . import attribution as attribution_mod
    outcome = {"passed": result.status == "passed", "output": (result.evidence or {}).get("output", "")}
    context = f"用例：{result.testcase.code}《{result.testcase.title}》\n状态：{result.status}"
    att = attribution_mod.classify(outcome, use_llm=True, context=context)
    result.attribution = att
    result.save(update_fields=["attribution"])
    from apps.core.audit import log_audit
    log_audit(current_operator(request), "result.ai_attribute", "execution_result", result.id,
              {"project_id": result.testcase.project_id, "category": att.get("category")})
    return ok({"attribution": att})


def result_trace_view(request, result_id: int):
    """下载某条执行结果的 Playwright trace（仅 TS 执行的结果有）；
    用 https://trace.playwright.dev 打开即可回放整段执行。"""
    from django.http import HttpResponse
    result = get_object_or_404(ExecutionResult, id=result_id)
    job_id = (result.evidence or {}).get("runner_job_id", "")
    if not job_id:
        return fail("该执行结果没有 trace 产物（仅 TS 执行生成）", status=404)
    from . import ts_client
    blob = ts_client.fetch_trace(job_id)
    if blob is None:
        return fail("trace 产物已不可用（执行服务未配置或任务已清理）", status=404)
    resp = HttpResponse(blob, content_type="application/zip")
    resp["Content-Disposition"] = f'attachment; filename="trace-result-{result_id}.zip"'
    return resp


def project_report_view(request, project_id: int):
    from apps.projects.models import Project
    from .reports import build_project_report
    project = get_object_or_404(Project, id=project_id)
    return ok(build_project_report(project))


@csrf_exempt
def create_plan_view(request, project_id: int):
    project = get_object_or_404(Project, id=project_id)
    data = parse_body(request)
    if request.method == "GET":
        from .plans import plan_schedule_dict
        rows = [{"id": pl.id, "name": pl.name, "snapshot": pl.snapshot, **plan_schedule_dict(pl)}
                for pl in project.test_plans.all().order_by("-id")]
        return ok({"plans": rows})
    if request.method != "POST":
        return fail("仅支持 POST", status=405)
    if not isinstance(data, dict) or not data.get("name") or not data.get("testcase_ids"):
        return fail("name 与 testcase_ids 必填")
    ids = data["testcase_ids"]
    if not isinstance(ids, list):
        return fail("testcase_ids 必须是数组", status=400)
    try:
        ids = [int(i) for i in ids]
    except (TypeError, ValueError):
        return fail("testcase_ids 必须全部是整数", status=400)
    from .plans import create_plan
    # A manually rebuilt plan needs the same target picker and permissions as its source.
    paths = dict(project.behavior_reviews.filter(
        testcase_id__in=ids, study__adapter__in=services.journeys.ADAPTERS,
        study__project=project, published_at__isnull=False
    ).values_list("testcase_id", "study_id"))
    if paths and (set(paths) != set(ids) or len(set(paths.values())) != 1):
        return fail("路径重放需要同一组探索的隔离环境，请将其他用例另建计划")
    try:
        plan = create_plan(project, data["name"], ids, journey=next(iter(paths.values()), None))
    except ValueError as exc:
        return fail(str(exc))
    return ok({"plan_id": plan.id, "snapshot": plan.snapshot}, status=201)

MATRIX_BROWSERS = {"chromium", "firefox", "webkit"}
MATRIX_DEVICES = {"iPhone 14", "iPhone 15", "Pixel 7", "Pixel 8", "iPad Pro 11"}


@csrf_exempt
def run_plan_view(request, plan_id: int):
    if request.method != "POST":
        return fail("仅支持 POST", status=405)
    plan = get_object_or_404(TestPlan.objects.select_related("project"), id=plan_id)
    data = parse_body(request)
    if not isinstance(data, dict) or not isinstance(data.get("base_url", ""), str):
        return fail("请输入有效的执行参数")
    if not plan.snapshot.get("cases"):
        return fail("计划中没有可复跑的快照，请先创建计划", status=409)
    error = _check_execution(request, plan.project, data, plan.snapshot.get("flow_study"), plan.snapshot.get("journey"))
    if error is not None:
        return error
    browsers = [b for b in (data.get("browsers") or []) if b in MATRIX_BROWSERS]
    devices = [d for d in (data.get("devices") or []) if d in MATRIX_DEVICES]
    matrix = {"browsers": browsers, "devices": devices} if (browsers or devices) else None
    from .plans import run_plan
    summary = run_plan(plan, base_url=data.get("base_url", ""), user=current_operator(request),
                       matrix=matrix)
    return ok(summary)
@csrf_exempt
def set_plan_schedule_view(request, plan_id: int):
    if request.method != "POST":
        return fail("仅支持 POST", status=405)
    plan = get_object_or_404(TestPlan, id=plan_id)
    data = parse_body(request)
    if not isinstance(data,dict):
        return fail("请输入有效的执行参数")
    error = _check_execution(request, plan.project, data, plan.snapshot.get("flow_study"), plan.snapshot.get("journey"))
    if error is not None:
        return error
    from .plans import compute_next_run, plan_schedule_dict
    plan.schedule_enabled = bool(data.get("enabled"))
    plan.schedule_type = data.get("type") or plan.schedule_type
    plan.schedule_time = data.get("time") or plan.schedule_time
    plan.interval_hours = int(data.get("interval_hours") or plan.interval_hours)
    plan.schedule_base_url = data.get("base_url", plan.schedule_base_url)
    plan.next_run_at = compute_next_run(plan) if plan.schedule_enabled else None
    plan.save()
    return ok({"plan_id": plan.id, **plan_schedule_dict(plan)})


@csrf_exempt
def scheduler_status_view(request):
    """调度器可观测性：心跳在 150 秒内视为运行中；无心跳时明确提示未运行，
    而不是只显示 next_run_at。status 查询本身不记审计（心跳写库已是记录）。"""
    from django.utils import timezone
    from .models import SchedulerHeartbeat, SchedulerLock, TestPlan
    now = timezone.now()
    hb = SchedulerHeartbeat.objects.filter(id=1).first()
    last_check = hb.last_check_at if hb else None
    running = bool(last_check and (now - last_check).total_seconds() <= 150)
    next_due = (TestPlan.objects.filter(schedule_enabled=True, next_run_at__isnull=False)
                .order_by("next_run_at").values_list("next_run_at", flat=True).first())
    overdue = TestPlan.objects.filter(schedule_enabled=True,
                                      next_run_at__lte=now).count()
    lock = SchedulerLock.objects.filter(name="scheduler").first()
    leader_active = bool(lock and lock.holder and lock.expires_at and lock.expires_at > now)
    return ok({
        "running": running,
        "last_check_at": last_check.isoformat() if last_check else None,
        "last_run_count": hb.last_run_count if hb else 0,
        "missed_run_count": hb.missed_run_count if hb else 0,
        "last_error": hb.last_error if hb else "",
        "next_due_at": next_due.isoformat() if next_due else None,
        "overdue": overdue,
        "leader": {
            "holder": lock.holder if lock else "",
            "active": leader_active,
            "expires_at": lock.expires_at.isoformat() if (lock and lock.expires_at) else None,
        },
        "message": "" if running else "调度器未运行：请在项目根执行 sh start-scheduler.sh（与 TS 版二选一）",
    })


@csrf_exempt
def scheduler_missed_runs_view(request):
    """GET /api/scheduler/missed-runs：返回最近 50 条调度漏跑告警事件。"""
    from apps.core.models import AuditLog
    from .models import SchedulerHeartbeat
    logs = AuditLog.objects.filter(action="missed_run").order_by("-created_at")[:50]
    hb = SchedulerHeartbeat.objects.filter(id=1).first()
    items = [
        {
            "id": log.id,
            "plan_id": log.detail.get("plan_id"),
            "plan_name": log.detail.get("plan_name", ""),
            "project_id": log.detail.get("project_id"),
            "expected_at": log.detail.get("expected_at"),
            "delay_seconds": log.detail.get("delay_seconds", 0),
            "created_at": log.created_at.isoformat(),
        }
        for log in logs
    ]
    return ok({
        "missed_runs": items,
        "total_missed_count": hb.missed_run_count if hb else len(items),
    })


def _int_in_range(data: dict, key: str, default: int, lo: int, hi: int) -> int:
    """取整型请求参数并夹到 [lo, hi]；非法值回退默认（探索式参数不是产品失败点）。"""
    try:
        value = int(data.get(key, default))
    except (TypeError, ValueError):
        value = default
    return max(lo, min(value, hi))


@csrf_exempt
def run_ui_explore_view(request, case_id: int):
    """UI 层探索式测试：生成 Playwright 随机/边界操作 spec，交执行服务真实运行。

    补齐概念图纸「探索式测试」只有接口层（HTTP 变异）的缺口：这里跑真实浏览器页面，
    采集 pageerror / console error / requestfailed / 5xx 作为证据，返回
    {status, output, errors, engine}。只接受 platform:web 用例。

    服务不可达（未配置 EXECUTOR_TS_URL 或连不上）按 skipped 处理：属环境问题，
    不误报产品失败、也不建缺陷。真正失败只回证据，由人判断后再决定是否建单。
    """
    if request.method != "POST":
        return fail("仅支持 POST", status=405)
    case = get_object_or_404(TestCase, id=case_id)
    data = parse_body(request)
    base_url = str(data.get("base_url") or "").strip()
    if not base_url:
        return fail("base_url 必填（UI 探索式测试必须打到真实页面）")
    if not base_url.lower().startswith(("http://", "https://")):
        return fail("base_url 必须是 http:// 或 https:// 开头", status=400)
    platforms = [t.split(":", 1)[1] for t in (case.tags or [])
                 if isinstance(t, str) and t.startswith("platform:")]
    if "web" not in platforms:
        return fail("仅支持 platform:web 用例：UI 探索式测试需要浏览器页面（当前标签："
                    + ("、".join(platforms) or "无 platform 标签") + "）")
    clicks = _int_in_range(data, "clicks", 10, 1, 50)
    seed = _int_in_range(data, "seed", 1, 0, 2 ** 31 - 1)
    timeout = _int_in_range(data, "timeout", 120, 10, 600)

    from apps.codegen.services import generate_ui_explore_ts
    spec = generate_ui_explore_ts(base_url, seed=seed, clicks=clicks)

    from . import ts_client
    outcome = ts_client.run_ts_spec(spec, base_url=base_url, timeout=timeout)
    if outcome is None:  # 未配置执行服务：环境跳过，不建缺陷
        return ok({"status": "skipped", "engine": "playwright-ts", "errors": [],
                   "skipped": True, "skipped_reason": "unconfigured",
                   "output": "[环境跳过] 未配置 TS 执行服务地址（EXECUTOR_TS_URL）。"
                             "启动 platform/runner 并设置该环境变量后重新执行。",
                   "base_url": base_url, "seed": seed, "clicks": clicks})

    skipped = bool(outcome.get("skipped"))
    passed = bool(outcome.get("passed")) and not skipped
    status = "skipped" if skipped else ("passed" if passed else "failed")
    output = str(outcome.get("output") or "")
    errors: list[str] = []
    summary: list[str] = []
    if not skipped:
        for item in outcome.get("tests") or []:
            err = str(item.get("error") or "").strip()
            if err:
                errors.append(err)
        summary = [line.strip() for line in output.splitlines()
                   if line.strip().startswith("[ui-explore]")]
    return ok({"status": status, "output": output, "errors": errors, "summary": summary,
               "engine": outcome.get("engine") or "playwright-ts",
               "skipped": skipped, "base_url": base_url, "seed": seed, "clicks": clicks,
               "runner_job_id": outcome.get("runner_job_id"),
               "tests": outcome.get("tests") or []})
