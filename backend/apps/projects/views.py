from django.shortcuts import get_object_or_404
from django.views.decorators.csrf import csrf_exempt
from apps.core.api import ok, fail, parse_body, current_operator
from .models import Project, ProjectMember, DiscoveredApi
from . import discovery, security_scan

@csrf_exempt
def projects(request):
    from apps.core.permissions import can_delete_project
    operator = current_operator(request)
    if request.method == "POST":
        data = parse_body(request)
        if not data.get("name") or not data.get("key"):
            return fail("name 与 key 必填")
        from django.db import IntegrityError, transaction
        try:
            with transaction.atomic():
                project = Project.objects.create(name=data["name"], key=data["key"],
                                                 description=data.get("description", ""), owner=operator,
                                                 allowed_hosts=data.get("allowed_hosts", []))
                ProjectMember.objects.create(project=project, user=operator, role="owner")
        except IntegrityError:
            return fail("项目标识已被当前项目使用", status=409)
        return ok({"id": project.id, "name": project.name, "key": project.key,
                   "role": "owner", "can_write": True, "can_delete": True}, status=201)
    from django.db.models import Q
    qs = Project.objects.all()
    is_super = getattr(operator, "is_superuser", False)
    if not is_super:
        qs = qs.filter(Q(owner=operator) | Q(members__user=operator)).distinct()
    project_list = list(qs.order_by("id"))
    member_roles = {
        m.project_id: m.role
        for m in ProjectMember.objects.filter(project__in=project_list, user=operator)
    }
    rows = []
    for p in project_list:
        role = "owner" if (p.owner_id == operator.id or is_super) else member_roles.get(p.id, "viewer")
        can_write = bool(is_super or p.owner_id == operator.id or role in ("owner", "admin", "tester"))
        rows.append({
            "id": p.id,
            "name": p.name,
            "key": p.key,
            "role": role,
            "can_write": can_write,
            "can_delete": can_delete_project(operator, p),
        })
    return ok({"projects": rows})

def health(request):
    from django.db import connection
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
        db_ok = True
    except Exception:
        db_ok = False
    return ok({"status": "ok" if db_ok else "degraded", "database": db_ok})

@csrf_exempt
def discover_interfaces(request, project_id: int):
    project = get_object_or_404(Project, id=project_id)
    if request.method == "GET":
        rows = [{"id": a.id, "method": a.method, "path": a.path, "summary": a.summary, "source": a.source,
                 "framework": a.framework, "language": a.language, "location": a.location}
                for a in project.discovered_apis.all().order_by("path")]
        return ok({"apis": rows})
    data = parse_body(request)
    path = (data.get("path") or "").strip()
    if path:
        import os
        if not os.path.isdir(path):
            return fail(f"代码目录不存在：{path}", status=400)
        from . import archscan
        try:
            scan_meta = archscan.scan_path(path)
        except ValueError as exc:
            return fail(str(exc), status=400)
    else:
        scan_meta = None
    saved = discovery.discover(project, openapi_text=data.get("openapi", ""),
                               source_code=data.get("source_code", ""), path=path)
    payload = {"discovered": len(saved),
               "apis": [{"id": a.id, "method": a.method, "path": a.path, "framework": a.framework,
                         "language": a.language, "location": a.location} for a in saved]}
    if scan_meta is not None:
        payload["scan"] = {"root": scan_meta["root"], "files_scanned": scan_meta["files_scanned"],
                           "files_skipped": scan_meta["files_skipped"],
                           "frameworks": scan_meta["frameworks"],
                           "duration_ms": scan_meta["duration_ms"],
                           "errors": scan_meta["errors"]}
    if (data.get("openapi") or "").strip():
        from . import contract
        info = contract.record_snapshot(project, data["openapi"], user=current_operator(request))
        if info is not None:
            payload["contract"] = info
    return ok(payload, status=201)


@csrf_exempt
def scenarios_view(request, project_id: int):
    """流程级高阶场景：从业务流生成多步骤用例（规则版，真实接口）。"""
    project = get_object_or_404(Project, id=project_id)
    if request.method == "GET":
        rows = [{"id": c.id, "code": c.code, "title": c.title, "status": c.status,
                 "current_version": c.current_version}
                for c in project.testcases.all().order_by("-id")[:300]
                if "scenario" in (c.tags or [])][:50]
        return ok({"cases": rows})
    if request.method != "POST":
        return fail("仅支持 GET/POST", status=405)
    data = parse_body(request)
    from .scenarios import generate_scenarios
    try:
        limit = int(data.get("limit") or 12)
    except (TypeError, ValueError):
        return fail("limit 必须是整数", status=400)
    out = generate_scenarios(project, user=current_operator(request),
                             use_llm=bool(data.get("use_llm", False)), limit=limit)
    return ok(out, status=201 if out.get("created") else 200)


def api_contract_view(request, project_id: int):
    """轻量契约层：OpenAPI 快照版本 + 最近一次破坏性变更与受影响用例。"""
    project = get_object_or_404(Project, id=project_id)
    from . import contract
    return ok(contract.contract_overview(project))


@csrf_exempt
def env_recipes_view(request, project_id: int):
    """临时环境配方：创建（校验 compose 并解析服务清单）与列表。"""
    project = get_object_or_404(Project, id=project_id)
    from . import envrecipes
    from .models import EnvRecipe
    if request.method == "POST":
        data = parse_body(request)
        name = (data.get("name") or "").strip()
        compose_yaml = data.get("compose_yaml") or ""
        if not name or not compose_yaml.strip():
            raise ValueError("需要 name 与 compose_yaml")
        services = envrecipes.parse_services(compose_yaml)
        recipe = EnvRecipe.objects.create(project=project, name=name, compose_yaml=compose_yaml,
                                          services=services, created_by=current_operator(request))
        return ok(envrecipes.serialize(recipe), status=201)
    recipes = EnvRecipe.objects.filter(project=project)[:30]
    return ok({"recipes": [envrecipes.serialize(r) for r in recipes]})


@csrf_exempt
def env_recipe_action_view(request, recipe_id: int, action: str):
    from . import envrecipes
    from .models import EnvRecipe
    recipe = get_object_or_404(EnvRecipe, id=recipe_id)
    if action not in ("up", "down"):
        raise ValueError("action 只能是 up / down")
    if action == "up":
        envrecipes.recipe_up(recipe)
    else:
        data = parse_body(request)
        envrecipes.recipe_down(recipe, remove_volumes=bool(data.get("remove_volumes")))
    return ok(envrecipes.serialize(recipe))


@csrf_exempt
def api_fuzz_view(request, project_id: int):
    """接口属性化 Fuzz（Schemathesis）：基于最近契约快照对真实服务做属性化测试。"""
    project = get_object_or_404(Project, id=project_id)
    from . import fuzz
    from .models import ApiFuzzRun
    if request.method == "POST":
        data = parse_body(request)
        base_url = (data.get("base_url") or "").strip()
        if not base_url:
            raise ValueError("需要 base_url（被测服务地址）")
        run = fuzz.run_fuzz(project, base_url=base_url,
                            max_examples=int(data.get("max_examples") or 30),
                            user=current_operator(request))
        return ok(fuzz.serialize(run), status=201)
    runs = ApiFuzzRun.objects.filter(project=project)[:20]
    return ok({"runs": [fuzz.serialize(r) for r in runs]})

@csrf_exempt
def cancel_api_fuzz_view(request, project_id: int, run_id: int):
    """取消一次接口 Fuzz 运行（仅 POST；running 改为 cancelled，已终态原样返回）。"""
    project = get_object_or_404(Project, id=project_id)
    from .models import ApiFuzzRun
    run = get_object_or_404(ApiFuzzRun, id=run_id, project=project)
    if request.method != "POST":
        return fail("仅支持 POST")
    from . import fuzz
    run = fuzz.cancel_fuzz_run(run.id, user=current_operator(request))
    return ok(fuzz.serialize(run))

@csrf_exempt
def import_postman_view(request, project_id: int):
    """导入 Postman 集合 -> 接口清单（之后可一键生成用例）。"""
    import hashlib, json as _json
    project = get_object_or_404(Project, id=project_id)
    data = parse_body(request)
    collection = data.get("collection")
    if isinstance(collection, str):
        try:
            collection = _json.loads(collection)
        except ValueError:
            return fail("collection 不是合法 JSON")
    if not isinstance(collection, dict):
        return fail("collection 必填：Postman 集合 JSON")
    saved = []
    for row in discovery.parse_postman_collection(collection):
        fp = hashlib.sha256(f"{row['method']} {row['path']}".encode()).hexdigest()[:32]
        api, _created = DiscoveredApi.objects.update_or_create(
            project=project, fingerprint=fp,
            defaults={"method": row["method"], "path": row["path"],
                      "summary": row["summary"][:300], "source": "postman"})
        saved.append(api)
    return ok({"discovered": len(saved),
               "apis": [{"id": a.id, "method": a.method, "path": a.path} for a in saved]}, status=201)

@csrf_exempt
def generate_cases_from_apis(request, project_id: int):
    """发现接口 -> 一键生成接口用例，并可同时生成代码。"""
    project = get_object_or_404(Project, id=project_id)
    operator = current_operator(request)
    data = parse_body(request)
    api_ids = data.get("api_ids") or list(project.discovered_apis.values_list("id", flat=True))
    from apps.testcases.services import create_testcase
    from apps.codegen.services import generate_for_testcase
    created = []
    from apps.projects import knowledge as _kb
    for api in project.discovered_apis.filter(id__in=api_ids):
        from apps.testcases.standard import compose_title
        strict = api.source == "openapi"
        subject = f"接口 {api.method if api.method != 'ANY' else 'GET'} {api.path}"
        scenario = (api.summary or "").strip()
        if not scenario or scenario.startswith("方法未声明"):
            scenario = "正常请求"
        expect_text = "返回 2xx 且结构符合契约" if strict else "服务端未 5xx（契约待补）"
        title = compose_title(subject, scenario, expect_text)
        kb_text, kb_refs = "", []
        try:
            kb_text, kb_refs = _kb.retrieve(project, f"{api.summary or ''} {api.path}")
        except Exception:
            pass
        steps = [{"action": f"{api.method} {api.path} 发起请求", "expected": expect_text}]
        tables = [r.split(":", 1)[1] for r in kb_refs if r.startswith("table:")]
        if tables:
            steps.append({"action": f"检查相关数据表（{'、'.join(tables[:3])}）的记录与字段变化",
                          "expected": "写入/更新符合业务规则，失败时无脏数据"})
        case = create_testcase(project, title, kind="api", user=operator,
                               steps=steps,
                               tags=["接口发现"] + [f"表:{t.split('.')[-1]}" for t in tables[:3]],
                               priority="P1", origin="discovery")
        if kb_refs:
            version = case.versions.order_by("-version_no").first()
            if version:
                version.test_data = {"knowledge_refs": kb_refs}
                version.save(update_fields=["test_data"])
        artifact_id = None
        if data.get("auto_code", True):
            artifact = generate_for_testcase(case, user=operator,
                                             method="GET" if api.method == "ANY" else api.method,
                                             path=api.path,
                                             language=data.get("language") or "py",
                                             response_fields=api.response_fields or {},
                                             request_params=api.request_params or {},
                                             strict_status=strict)
            artifact_id = artifact.id
        created.append({"case_id": case.id, "code": case.code, "artifact_id": artifact_id})
    return ok({"created": created}, status=201)

@csrf_exempt
def security_scan_view(request, project_id: int):
    project = get_object_or_404(Project, id=project_id)
    data = parse_body(request)
    base_url = data.get("base_url", "")
    if not base_url:
        return fail("base_url 必填")
    result = security_scan.scan(project, base_url)
    if not result["allowed"]:
        return fail(result["error"], status=403)
    return ok(result)

def collect_environment_checks(base_url: str = "") -> list:
    """环境自检的判定部分（与 environment_check 视图共用）：返回检查项列表，
    每项 {name, ok, note?}。供一键全流程的 env_check 阶段复用。"""
    import importlib.util
    import requests as rq
    checks = []
    from django.db import connection
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
        db_ok = True
    except Exception:
        db_ok = False
    checks.append({"name": "平台数据库", "ok": db_ok})
    checks.append({"name": "pytest 执行器", "ok": importlib.util.find_spec("pytest") is not None})
    checks.append({"name": "playwright（UI 执行）", "ok": importlib.util.find_spec("playwright") is not None,
                   "note": "未安装时 UI 用例会记为环境跳过，不误报 BUG"})
    from apps.core import llm as _llm
    llm_st = _llm.status()
    checks.append({"name": "大模型（magpie）", "ok": llm_st["ok"] if llm_st["configured"] else True,
                   "note": (llm_st["model"] or llm_st["note"]) if llm_st["configured"] else "未配置，语义功能走规则版"})
    from apps.executions.provision import status as _prov_status
    ps = _prov_status()
    checks.append({"name": "UI 执行环境（Playwright+Chromium）",
                   "ok": ps["playwright"] and ps["chromium"],
                   "note": "缺失时点下方「自动补齐环境」安装"})
    from apps.core.engines import find_engine as _find_engine
    _docker_bin = _find_engine("DOCKER_BIN", "docker", "docker")
    checks.append({"name": "Docker", "ok": bool(_docker_bin),
                   "note": "已安装，可用 start-prod.sh 起 MySQL 生产形态" if _docker_bin else "未安装，生产形态不可用（开发模式不受影响）"})
    from django.conf import settings as _s
    db_engine = _s.DATABASES["default"]["ENGINE"]
    checks.append({"name": "数据库模式", "ok": True,
                   "note": "MySQL 生产模式" if "mysql" in db_engine else "SQLite 开发模式"})
    try:
        appium = rq.get("http://127.0.0.1:4723/status", timeout=3)
        appium_ok = appium.status_code == 200
    except rq.RequestException:
        appium_ok = False
    checks.append({"name": "Appium 服务", "ok": appium_ok,
                   "note": "已启动，App 用例可真机执行" if appium_ok else "未启动（127.0.0.1:4723），App 用例会记为环境跳过"})
    if base_url:
        try:
            resp = rq.get(base_url, timeout=8)
            checks.append({"name": f"被测地址 {base_url}", "ok": resp.status_code < 500,
                           "note": f"HTTP {resp.status_code}"})
        except rq.RequestException as exc:
            checks.append({"name": f"被测地址 {base_url}", "ok": False, "note": str(exc)[:200]})
    return checks


@csrf_exempt
def environment_check(request, project_id: int):
    """环境自检：平台 DB、被测地址可达性、执行器（pytest/playwright）可用性。"""
    project = get_object_or_404(Project, id=project_id)
    data = parse_body(request)
    checks = collect_environment_checks(data.get("base_url", ""))
    return ok({"project_id": project.id, "checks": checks,
               "all_ok": all(c["ok"] for c in checks)})


@csrf_exempt
def provision_view(request, project_id: int):
    """环境自动补齐：安装缺失的执行依赖与浏览器，返回每步日志。"""
    get_object_or_404(Project, id=project_id)
    data = parse_body(request)
    from apps.executions.provision import provision
    return ok(provision(dry_run=bool(data.get("dry_run"))))


@csrf_exempt
def knowledge_view(request, project_id: int):
    """GET：最近一次项目世界模型；POST：重建（code_path/db_path 可选）。"""
    project = get_object_or_404(Project, id=project_id)
    from . import knowledge
    if request.method == "POST":
        import os as _os
        data = parse_body(request)
        code_path = (data.get("code_path") or "").strip()
        db_dsn = (data.get("db_url") or data.get("db_path") or "").strip()
        if code_path and not _os.path.isdir(code_path):
            return fail(f"代码目录不存在或不是目录：{code_path}", status=400)
        if db_dsn and not db_dsn.startswith(("postgres", "mysql", "sqlite:///")) and not _os.path.isfile(db_dsn):
            return fail(f"数据库不存在：{db_dsn}（可填 SQLite 文件路径，或 postgres:// / mysql:// 连接串）", status=400)
        try:
            snap = knowledge.build(project, code_path=code_path, db_path=db_dsn,
                                   user=current_operator(request),
                                   incremental=bool(data.get("incremental")))
        except ValueError as exc:
            return fail(str(exc), status=400)
        from apps.core.audit import log_audit
        log_audit(current_operator(request), "project.knowledge_rebuild", "project", project.id,
                  {"project_id": project.id, "version": snap.version, **snap.stats})
        return ok(knowledge.serialize(snap), status=201)
    snap = knowledge.latest(project)
    if snap is None:
        return ok({"status": "empty", "stats": {}, "sections": {}})
    section = request.GET.get("section", "")
    full = request.GET.get("full") == "1"
    data = knowledge.serialize(snap, include_sections=full or bool(section), section=section)
    # 新鲜度：内容指纹（含正文版本），不只比数量
    live_fp = knowledge.fingerprints(project)
    stored = (snap.sources or {}).get("fingerprints") or {}
    changed = [k for k, v in live_fp.items() if stored.get(k) and stored[k] != v]
    key_map = {"requirements": "requirements", "requirement_versions": "requirements",
               "apis": "apis", "testcases": "testcases",
               "defects": "defects", "elements": "elements"}
    stale_keys = sorted({key_map[k] for k in changed if k in key_map})
    data["live_fingerprints"] = live_fp
    data["stale"] = bool(stale_keys)
    data["stale_keys"] = stale_keys
    return ok(data)


@csrf_exempt
def regression_pick_view(request, project_id: int):
    project = get_object_or_404(Project, id=project_id)
    from .regression import pick
    data = parse_body(request) if request.method == "POST" else {}
    days = int(data.get("since_days") or request.GET.get("since_days") or 14)
    limit = min(int(data.get("limit") or request.GET.get("limit") or 40), 200)
    req_ids = data.get("requirement_ids") or None
    return ok(pick(project, since_days=days, requirement_ids=req_ids, limit=limit))


@csrf_exempt
def design_matrix_view(request, project_id: int):
    """组合设计：POST factors / api_id / requirement_id，返回两两覆盖的组合行。"""
    project = get_object_or_404(Project, id=project_id)
    from .combos import pairwise, factors_from_requirement
    data = parse_body(request) if request.method == "POST" else {}
    factors = data.get("factors")
    api_id = data.get("api_id")
    if not factors and api_id:
        api = project.discovered_apis.filter(id=api_id).first()
        if not api:
            return fail("接口不存在", status=404)
        req_names = [p.get("name") for p in (api.request_params or {}).get("parameters", [])
                     if isinstance(p, dict) and p.get("name")]
        factors = [{"name": name, "values": ["正常", "缺失", "空值", "超长"]} for name in req_names[:6]]
    if not factors and data.get("requirement_id"):
        from apps.requirements_mgmt.models import Requirement
        req = Requirement.objects.filter(id=data["requirement_id"], project=project).first()
        if not req:
            return fail("需求不存在", status=404)
        factors = factors_from_requirement(req)
    rows = pairwise(factors or [], limit=min(int(data.get("limit") or 60), 200))
    return ok({"factors": factors or [], "rows": rows, "count": len(rows)})


@csrf_exempt
@csrf_exempt
def assistant_tool_view(request, project_id: int):
    """只读工具调用：POST {tool, args}；每次调用落审计。"""
    project = get_object_or_404(Project, id=project_id)
    if request.method != "POST":
        return fail("仅支持 POST", status=405)
    data = parse_body(request)
    name = str(data.get("tool") or "")
    from apps.core.tools import call_tool, TOOLS
    try:
        out = call_tool(project, name, data.get("args") or {})
    except ValueError as exc:
        return fail(str(exc), status=400)
    from apps.core.audit import log_audit
    log_audit(current_operator(request), "assistant.tool", "project", project.id,
              {"project_id": project.id, "tool": name})
    return ok({"tool": name, "result": out, "available": TOOLS})


@csrf_exempt
def gate_schedule_view(request, project_id: int):
    project = get_object_or_404(Project, id=project_id)
    if request.method == "GET":
        from .models import ReleaseDecision
        last = ReleaseDecision.objects.filter(project=project).first()
        return ok({"enabled": project.gate_enabled,
                   "interval_hours": project.gate_interval_hours,
                   "min_coverage": project.gate_min_coverage,
                   "last_gate_at": project.last_gate_at.isoformat() if project.last_gate_at else None,
                   "last_decision": {"verdict": last.verdict, "at": last.created_at.isoformat()} if last else None})
    data = parse_body(request)
    if "enabled" in data:
        project.gate_enabled = bool(data["enabled"])
    if "interval_hours" in data:
        try:
            hours = int(data["interval_hours"])
        except (TypeError, ValueError):
            return fail("interval_hours 必须是整数", status=400)
        project.gate_interval_hours = max(1, min(hours, 720))
    if "min_coverage" in data:
        try:
            project.gate_min_coverage = max(0.0, min(float(data["min_coverage"]), 1.0))
        except (TypeError, ValueError):
            return fail("min_coverage 必须是 0-1 的小数", status=400)
    project.save(update_fields=["gate_enabled", "gate_interval_hours", "gate_min_coverage", "updated_at"])
    from apps.core.audit import log_audit
    log_audit(current_operator(request), "project.gate_schedule", "project", project.id,
              {"project_id": project.id, "enabled": project.gate_enabled,
               "interval_hours": project.gate_interval_hours})
    return ok({"enabled": project.gate_enabled, "interval_hours": project.gate_interval_hours,
               "min_coverage": project.gate_min_coverage})


@csrf_exempt
def task_checks_view(request, project_id: int):
    project = get_object_or_404(Project, id=project_id)
    from .models import TaskCheck
    if request.method == "GET":
        return ok({"checks": [_task_check_json(c) for c in TaskCheck.objects.filter(project=project)]})
    data = parse_body(request)
    if not data.get("name"):
        return fail("name 必填", status=400)
    valid_kinds = {k for k, _ in __import__("apps.projects.models", fromlist=["TaskCheck"]).TaskCheck.KIND}
    kind = data.get("kind") if data.get("kind") in valid_kinds else "sql_absent"
    try:
        interval = int(data.get("interval_minutes") or 15)
    except (TypeError, ValueError):
        return fail("interval_minutes 必须是整数", status=400)
    config = data.get("config") or {}
    if not isinstance(config, dict):
        return fail("config 必须是对象（dict）", status=400)
    check = TaskCheck.objects.create(project=project, name=str(data["name"])[:120], kind=kind,
                                     config=config,
                                     enabled=bool(data.get("enabled", True)),
                                     interval_minutes=max(1, min(interval, 1440)))
    from apps.core.audit import log_audit
    log_audit(current_operator(request), "project.task_check_create", "project", project.id,
              {"project_id": project.id, "check_id": check.id, "kind": check.kind})
    return ok(_task_check_json(check), status=201)


def _task_check_json(c) -> dict:
    return {"id": c.id, "name": c.name, "kind": c.kind, "config": c.config,
            "enabled": c.enabled, "interval_minutes": c.interval_minutes,
            "last_run_at": c.last_run_at.isoformat() if c.last_run_at else None,
            "last_status": c.last_status, "last_result": c.last_result}


@csrf_exempt
def task_check_detail_view(request, check_id: int):
    from .models import TaskCheck
    check = get_object_or_404(TaskCheck, id=check_id)
    if request.method == "DELETE":
        check.delete()
        return ok({"deleted": True})
    if request.method == "PATCH":
        data = parse_body(request)
        if "enabled" in data:
            check.enabled = bool(data["enabled"])
        if "interval_minutes" in data:
            try:
                interval = int(data["interval_minutes"])
            except (TypeError, ValueError):
                return fail("interval_minutes 必须是整数", status=400)
            check.interval_minutes = max(1, min(interval, 1440))
        if "config" in data:
            config = data["config"] or {}
            if not isinstance(config, dict):
                return fail("config 必须是对象（dict）", status=400)
            check.config = config
        check.save()
        return ok(_task_check_json(check))
    return fail("仅支持 PATCH/DELETE", status=405)


@csrf_exempt
def task_check_run_view(request, check_id: int):
    from .models import TaskCheck
    check = get_object_or_404(TaskCheck, id=check_id)
    from apps.executions.taskcheck import run_check
    return ok(run_check(check))


def trend_view(request, project_id: int):
    project = get_object_or_404(Project, id=project_id)
    from .trend import build as trend_build
    try:
        days = int(request.GET.get("days", 14))
    except (TypeError, ValueError):
        return fail("days 必须是整数", status=400)
    return ok(trend_build(project, max(1, min(days, 365))))


def drift_view(request, project_id: int):
    project = get_object_or_404(Project, id=project_id)
    from .loop import drift
    return ok(drift(project))


def ai_quality_view(request, project_id: int):
    project = get_object_or_404(Project, id=project_id)
    from .loop import ai_quality
    return ok(ai_quality(project))


def gate_view(request, project_id: int):
    project = get_object_or_404(Project, id=project_id)
    from .loop import gate
    try:
        min_cov = float(request.GET.get("min_coverage", 0.8))
    except (TypeError, ValueError):
        return fail("min_coverage 必须是 0-1 的小数", status=400)
    if not 0 <= min_cov <= 1:
        return fail("min_coverage 必须在 0-1 之间", status=400)
    return ok(gate(project, min_coverage=min_cov))


def release_decision_view(request, project_id: int):
    project = get_object_or_404(Project, id=project_id)
    from .release import decide
    from .models import ReleaseDecision
    if request.method == "POST":
        data = parse_body(request)
        out = decide(project, use_llm=bool(data.get("use_llm")))
        from apps.core.audit import log_audit
        log_audit(current_operator(request), "project.release_decision", "project", project.id,
                  {"project_id": project.id, "verdict": out["verdict"]})
        return ok(out, status=201)
    row = ReleaseDecision.objects.filter(project=project).first()
    if not row:
        return ok({"verdict": "", "reasons": [], "evidence": [], "note": "还没有发布判断"})
    return ok({"verdict": row.verdict, "reasons": row.reasons, "evidence": row.evidence,
               "summary": row.summary, "source": row.source,
               "created_at": row.created_at.isoformat()})


def risk_ranking_view(request, project_id: int):
    project = get_object_or_404(Project, id=project_id)
    from .risk import rank
    try:
        limit = int(request.GET.get("limit", 30))
    except (TypeError, ValueError):
        return fail("limit 必须是整数", status=400)
    return ok({"rows": rank(project, limit=max(1, min(limit, 200)))})


@csrf_exempt
def environment_check_view(request, project_id: int):
    """环境自检：缺什么、怎么装、装完点复检（不自动安装）。"""
    get_object_or_404(Project, id=project_id)
    from apps.executions.envcheck import check_all
    return ok(check_all(os_override=request.GET.get("os", ""),
                        appium_url=request.GET.get("appium_url", "")))


def standard_report_view(request, project_id: int):
    """ISO 29119 对齐报告：JSON 或 markdown（全部数字来自真实数据）。"""
    project = get_object_or_404(Project, id=project_id)
    from .standards import build_report
    report = build_report(project)
    if request.GET.get("format") == "markdown":
        from django.http import HttpResponse
        return HttpResponse(report["markdown"], content_type="text/markdown; charset=utf-8")
    return ok(report)


def execution_capabilities_view(request, project_id: int):
    project = get_object_or_404(Project, id=project_id)
    from . import knowledge
    snap = knowledge.latest(project)
    profile = (snap.sections or {}).get("stack_profile") if snap else {}
    platforms = (profile or {}).get("platforms") or []
    from apps.executions.drivers import status as driver_status
    ready = {d["platform"]: d for d in driver_status()}
    web_api = {"web": "playwright", "api": "http"}
    supported, unsupported = [], []
    for p in (platforms or ["api"]):
        if p in web_api:
            supported.append({"platform": p, "driver": web_api[p], "status": "ready"})
        elif p in ready and ready[p]["available"]:
            supported.append({"platform": p, "driver": ready[p]["engine"], "status": "ready"})
        else:
            reason = (ready.get(p) or {}).get("reason") or "该平台执行驱动未实现"
            unsupported.append({"platform": p, "driver": "", "status": "unsupported", "reason": reason})
    return ok({"supported": supported, "unsupported": unsupported,
               "drivers": driver_status(),
               "note": "" if not unsupported else "未适配平台用例会被拒绝执行并明确报错，不会伪造通过"})


def design_summary_view(request, project_id: int):
    """设计汇总：用例按平台/测试类型分布，以及未适配平台的用例数。"""
    project = get_object_or_404(Project, id=project_id)
    from apps.testcases.models import TestCase
    from collections import Counter
    cases = list(TestCase.objects.filter(project=project))
    platforms, types, gaps, untagged = Counter(), Counter(), 0, 0
    for c in cases:
        for tag in (c.tags or []):
            if tag.startswith("platform:"):
                platforms[tag.split(":", 1)[1]] += 1
            elif tag.startswith("类型:"):
                types[tag.split(":", 1)[1]] += 1
        if "平台未适配" in (c.tags or []):
            gaps += 1
        if not any(t.startswith("platform:") for t in (c.tags or [])):
            untagged += 1
    from . import knowledge
    snap = knowledge.latest(project)
    stack_gaps = ((snap.sections or {}).get("capability_matrix") or {}).get("gaps", []) if snap else []
    return ok({"cases": len(cases), "by_platform": dict(platforms), "by_type": dict(types),
               "unsupported_platform_cases": gaps, "untagged_cases": untagged,
               "stack_gaps": stack_gaps})


def stack_profile_view(request, project_id: int):
    project = get_object_or_404(Project, id=project_id)
    from . import knowledge
    from .capabilities import evaluate
    snap = knowledge.latest(project)
    if snap is None:
        return ok({"profile": {}, "matrix": {"supported": [], "gaps": []},
                   "note": "尚未构建项目知识库"})
    sec = snap.sections or {}
    profile = sec.get("stack_profile") or {}
    return ok({"profile": profile, "matrix": evaluate(profile),
               "built_at": snap.created_at.isoformat()})


def entity_graph_view(request, project_id: int):
    project = get_object_or_404(Project, id=project_id)
    from . import knowledge
    snap = knowledge.latest(project)
    if snap is None:
        return ok({"nodes": [], "edges": [], "note": "尚未构建项目知识库"})
    sec = snap.sections or {}
    return ok({"entity_graph": sec.get("entity_graph") or {"nodes": [], "edges": []},
               "state_candidates": sec.get("state_candidates") or []})


def knowledge_search_view(request, project_id: int):
    project = get_object_or_404(Project, id=project_id)
    from . import knowledge
    snap = knowledge.latest(project)
    if snap is None:
        return ok({"hits": [], "note": "尚未构建项目知识库"})
    q = request.GET.get("q", "")
    return ok({"query": q, "hits": knowledge.search(snap, q)})


def knowledge_versions_view(request, project_id: int):
    project = get_object_or_404(Project, id=project_id)
    from .models import ProjectKnowledge
    rows = ProjectKnowledge.objects.filter(project=project)[:20]
    return ok({"versions": [{"id": s.id, "version": s.version, "built_at": s.created_at.isoformat(),
                             "stats": s.stats, "sources": s.sources} for s in rows]})


@csrf_exempt
def ai_flows_view(request, project_id: int):
    """业务流/状态机模型：POST 生成（可 use_llm），GET 取最近一次。"""
    project = get_object_or_404(Project, id=project_id)
    from .flows import generate_flows
    from .models import BusinessFlow
    if request.method == "POST":
        data = parse_body(request)
        out = generate_flows(project, use_llm=bool(data.get("use_llm", True)))
        from apps.core.audit import log_audit
        log_audit(current_operator(request), "project.ai_flows", "project", project.id,
                  {"project_id": project.id, "source": out["source"], "flows": len(out["flows"])})
        return ok(out, status=201)
    row = BusinessFlow.objects.filter(project=project).first()
    if not row:
        return ok({"flows": [], "source": "", "note": "还没有业务流模型"})
    return ok({"id": row.id, "source": row.source, "model": row.model, "flows": row.flows,
               "created_at": row.created_at.isoformat()})


def test_plan_view(request, project_id: int):
    project = get_object_or_404(Project, id=project_id)
    from .standards import build_test_plan
    return ok(build_test_plan(project))


def process_audit_view(request, project_id: int):
    project = get_object_or_404(Project, id=project_id)
    from .standards import process_audit
    return ok(process_audit(project))


@csrf_exempt
def test_levels_view(request, project_id: int):
    """单元/集成级 JUnit 报告：GET 最近 20 条导入记录；POST {level, xml} 导入并返回摘要。"""
    project = get_object_or_404(Project, id=project_id)
    from apps.executions.models import TestLevelRun
    from apps.executions import testlevels

    if request.method == "GET":
        rows = []
        latest_cov_by_level: dict[str, float] = {}
        for r in TestLevelRun.objects.filter(project=project).order_by("-id")[:20]:
            cov = (r.report or {}).get("coverage_pct")
            if cov is not None and r.level not in latest_cov_by_level:
                latest_cov_by_level[r.level] = cov
            rows.append({
                "id": r.id, "level": r.level, "level_label": testlevels.LEVELS.get(r.level, r.level),
                "source": r.source, "total": r.total, "passed": r.passed, "failed": r.failed,
                "skipped": r.skipped, "duration_ms": r.duration_ms,
                "coverage_pct": cov,
                "created_at": r.created_at.isoformat() if r.created_at else "",
            })
        return ok({
            "runs": rows,
            "coverage_by_level": latest_cov_by_level,
            "levels": [{"code": c, "label": label} for c, label in testlevels.LEVELS.items()],
        })

    if request.method != "POST":
        return fail("只支持 GET / POST", status=405)

    data = parse_body(request)
    level = data.get("level")
    xml = data.get("xml")
    if not isinstance(level, str) or not level.strip():
        return fail(f"level 必填，可选 {'/'.join(testlevels.LEVELS)}", status=400)
    if not isinstance(xml, str) or not xml.strip():
        return fail("xml 必填，且必须是 JUnit XML 字符串（不接受文件/对象）", status=400)
    cov_pct = data.get("coverage_pct")
    if cov_pct is not None:
        try:
            cov_pct = float(cov_pct)
        except (TypeError, ValueError):
            return fail("coverage_pct 必须是数字", status=400)
    cov_output = data.get("coverage_output") if isinstance(data.get("coverage_output"), str) else None
    try:
        summary = testlevels.import_report(
            project,
            level.strip(),
            xml,
            user=current_operator(request),
            coverage_pct=cov_pct,
            coverage_output=cov_output,
        )
    except ValueError as exc:
        return fail(str(exc), status=400)
    return ok(summary, status=201)


@csrf_exempt
def test_levels_run_view(request, project_id: int):
    """POST：平台直接在被测项目代码目录执行其自带单元/集成测试（source=sut-run）。

    body {level: unit|integration, command: str, timeout?: int, junit_path?: str}；
    只接受 POST（执行是一次副作用动作），无 code_path / 非法命令一律 400。
    """
    project = get_object_or_404(Project, id=project_id)
    if request.method != "POST":
        return fail("只支持 POST（执行动作，无 GET 列表）", status=405)

    from apps.executions import suttests

    data = parse_body(request)
    level = data.get("level")
    if not isinstance(level, str) or not level.strip():
        return fail("level 必填，可选 unit/integration", status=400)
    command = data.get("command")
    if not isinstance(command, str) or not command.strip():
        return fail("command 必填，且必须是字符串（如 \"pytest -q\"）", status=400)
    timeout = data.get("timeout")
    junit_path = data.get("junit_path")
    if junit_path is not None and not isinstance(junit_path, str):
        return fail("junit_path 必须是字符串（相对代码目录或绝对路径）", status=400)

    try:
        summary = suttests.run_sut_tests(project, level.strip(), command.strip(),
                                         user=current_operator(request),
                                         timeout=timeout, junit_path=junit_path)
    except ValueError as exc:
        return fail(str(exc), status=400)
    payload = dict(summary)
    payload["status"] = "passed" if summary["passed"] else "failed"
    payload["output"] = summary["output"][-2000:]   # 响应只给摘要，全量留在 TestLevelRun.report
    return ok(payload)


@csrf_exempt
def effectiveness_view(request, project_id: int):
    """效果基准：历史缺陷的可检测性（代理口径）。"""
    project = get_object_or_404(Project, id=project_id)
    from .benchmark import historical_defect_recall
    return ok(historical_defect_recall(project))


# 能力自评（探查/校准）
from .audit import capability_audit_view  # noqa: E402,F401


@csrf_exempt
def project_members_view(request, project_id: int):
    """项目成员：owner/admin 可增删；成员可查看。"""
    from django.contrib.auth import get_user_model
    from .models import ProjectMember
    project = get_object_or_404(Project, id=project_id)
    operator = current_operator(request)
    membership = ProjectMember.objects.filter(project=project, user=operator).first()
    can_manage = (project.owner_id == operator.id or operator.is_superuser
                  or (membership and membership.role in ("owner", "admin")))
    if request.method == "GET":
        if not (can_manage or membership):
            return fail("无权查看该项目成员", status=403)
        from apps.core.models import AuditLog
        rows = [{"user_id": m.user_id, "username": m.user.username, "role": m.role}
                for m in project.members.select_related("user").all()]
        logs = [
            {
                "id": log.id,
                "action": log.action,
                "actor": log.actor.username if log.actor else None,
                "detail": log.detail,
                "created_at": log.created_at.isoformat(),
            }
            for log in AuditLog.objects.filter(
                object_type="ProjectMember",
                object_id=str(project.id),
            ).select_related("actor")[:30]
        ]
        return ok({"members": rows, "can_manage": bool(can_manage),
                   "owner": project.owner.username, "audit_logs": logs})
    if not can_manage:
        return fail("只有 Owner/管理员可以管理成员", status=403)
    from apps.core.models import AuditLog
    data = parse_body(request)
    if request.method == "POST":
        username = str(data.get("username") or "").strip()
        role = str(data.get("role") or "tester")
        if role not in dict(ProjectMember.ROLE_CHOICES):
            return fail("role 不合法", status=400)
        user = get_user_model().objects.filter(username=username).first()
        if user is None:
            return fail(f"用户不存在：{username}", status=404)
        member, created = ProjectMember.objects.update_or_create(
            project=project, user=user, defaults={"role": role})
        AuditLog.objects.create(
            actor=operator,
            action="member_added" if created else "member_updated",
            object_type="ProjectMember",
            object_id=str(project.id),
            detail={
                "project_id": project.id,
                "user_id": user.id,
                "username": user.username,
                "role": member.role,
                "created": created,
            },
        )
        return ok({"user_id": user.id, "username": user.username, "role": member.role,
                   "created": created}, status=201 if created else 200)
    if request.method == "DELETE":
        try:
            user_id = int(data.get("user_id") or 0)
        except (TypeError, ValueError):
            return fail("user_id 必须是整数", status=400)
        if user_id == project.owner_id:
            return fail("不能移除项目 Owner", status=400)
        target_member = ProjectMember.objects.filter(project=project, user_id=user_id).select_related("user").first()
        if not target_member:
            return fail("该用户不是项目成员", status=404)
        target_username = target_member.user.username
        target_role = target_member.role
        target_member.delete()
        AuditLog.objects.create(
            actor=operator,
            action="member_removed",
            object_type="ProjectMember",
            object_id=str(project.id),
            detail={
                "project_id": project.id,
                "user_id": user_id,
                "username": target_username,
                "previous_role": target_role,
            },
        )
        return ok({"removed": user_id})
    return fail("仅支持 GET/POST/DELETE", status=405)


def _backup_dir():
    from pathlib import Path
    from django.conf import settings
    return Path(getattr(settings, "PLATFORM_BACKUP_DIR", Path(settings.BASE_DIR) / "backups"))


@csrf_exempt
def maintenance_view(request):
    """运维：备份列表、立即备份、清理预览（全局操作，仅登录用户；默认 dry-run）。"""
    from django.conf import settings
    from apps.core.management.commands.backup import backup_sqlite
    from apps.executions.management.commands.prune_runs import prune_older_than
    if request.method == "GET":
        folder = _backup_dir()
        rows = []
        if folder.exists():
            for p in sorted(folder.glob("platform-*"), reverse=True)[:50]:
                rows.append({"name": p.name, "size": p.stat().st_size,
                             "mtime": p.stat().st_mtime})
        return ok({"backups": rows, "dir": str(folder),
                   "db_engine": settings.DATABASES["default"]["ENGINE"]})
    if request.method != "POST":
        return fail("仅支持 GET/POST", status=405)
    data = parse_body(request)
    action = str(data.get("action") or "")
    if action == "backup":
        db = settings.DATABASES["default"]
        if not db["ENGINE"].endswith("sqlite3"):
            return fail("非 SQLite 库请在命令行执行 manage.py backup（pg_dump/mysqldump）", status=409)
        try:
            keep = int(data.get("keep") or 7)
        except (TypeError, ValueError):
            return fail("keep 必须是整数", status=400)
        try:
            out = backup_sqlite(db["NAME"], _backup_dir(), keep=keep)
        except Exception as exc:  # 内存库/文件缺失：明确配置错误，不吞
            return fail(f"备份失败：{exc}", status=409)
        return ok(out, status=201)
    if action == "prune":
        try:
            days = int(data.get("days") or 30)
        except (TypeError, ValueError):
            return fail("days 必须是整数", status=400)
        dry = not bool(data.get("confirm"))
        out = prune_older_than(days, dry_run=dry)
        return ok(out)
    return fail("action 只支持 backup/prune", status=400)


# ---------------------------------------------------------------- 度量基准（归因准确率 / 历史 BUG 复现）
@csrf_exempt
def benchmark_attribution_view(request, project_id: int):
    """POST：导入人工归因标签 {labels:[{execution_id, expected_category}]} 并计算指标，落 BenchmarkRun。"""
    project = get_object_or_404(Project, id=project_id)
    if request.method != "POST":
        return fail("仅支持 POST", status=405)
    from . import benchmarks
    data = parse_body(request)
    labels = data.get("labels")
    if labels is None:
        return fail("需要 labels：[{execution_id, expected_category}]", status=400)
    try:
        min_samples = int(data.get("min_samples") or benchmarks.MIN_SAMPLES)
    except (TypeError, ValueError):
        return fail("min_samples 必须是整数", status=400)
    try:
        payload = benchmarks.record_attribution_labels(
            project, labels, user=current_operator(request), min_samples=min_samples)
    except ValueError as exc:
        return fail(str(exc), status=400)
    return ok(payload)


@csrf_exempt
def benchmarks_view(request, project_id: int):
    """GET：基准运行列表（归因 + 复现），并带最新归因指标口径摘要。"""
    project = get_object_or_404(Project, id=project_id)
    if request.method != "GET":
        return fail("仅支持 GET", status=405)
    from . import benchmarks
    from .models import BenchmarkRun
    kind = (request.GET.get("kind") or "").strip()
    qs = BenchmarkRun.objects.filter(project=project)
    if kind:
        if kind not in dict(BenchmarkRun.KINDS):
            return fail("kind 只支持 attribution / reproduction", status=400)
        qs = qs.filter(kind=kind)
    try:
        limit = max(1, min(int(request.GET.get("limit") or 30), 200))
    except ValueError:
        limit = 30
    runs = qs.order_by("-created_at")[:limit]
    return ok({"kind": kind, "runs": [benchmarks.serialize_run(r) for r in runs],
               "attribution": benchmarks.attribution_summary(project)})


@csrf_exempt
def reproductions_view(request, project_id: int):
    """GET：复现用例列表；POST：创建（steps 校验）；POST 带 seed_from_defects 从历史缺陷派生。"""
    project = get_object_or_404(Project, id=project_id)
    from . import benchmarks
    from .models import ReproductionCase
    if request.method == "GET":
        cases = list(ReproductionCase.objects.filter(project=project)
                     .select_related("defect").order_by("-created_at")[:100])
        with_steps = [c for c in cases if c.steps]
        return ok({"cases": [benchmarks.serialize_case(c) for c in cases],
                   "needs_manual_steps": not with_steps,
                   "hint": "" if with_steps else
                           "需人工补充复现步骤：历史缺陷描述里没有可提取的明确接口"})
    if request.method != "POST":
        return fail("仅支持 GET/POST", status=405)
    data = parse_body(request)
    if data.get("seed_from_defects"):
        created = benchmarks.seed_reproduction_cases(
            project, user=current_operator(request),
            defect_codes=data.get("defect_codes") or None)
        return ok({"created": len(created),
                   "cases": [benchmarks.serialize_case(c) for c in created]}, status=201)
    name = (data.get("name") or "").strip()
    if not name:
        return fail("name 必填", status=400)
    try:
        steps = benchmarks.validate_steps(data.get("steps"))
    except ValueError as exc:
        return fail(str(exc), status=400)
    base_url = (data.get("base_url") or "").strip()
    if base_url and not base_url.lower().startswith(("http://", "https://")):
        return fail("base_url 必须是 http:// 或 https:// 开头", status=400)
    defect = None
    if data.get("defect_id"):
        from apps.defects.models import Defect
        defect = Defect.objects.filter(id=int(data["defect_id"]), project=project).first()
        if defect is None:
            return fail("缺陷不存在或不属于该项目", status=400)
    case = ReproductionCase.objects.create(
        project=project, defect=defect, name=name[:200], steps=steps, base_url=base_url,
        status="draft", created_by=current_operator(request))
    return ok(benchmarks.serialize_case(case), status=201)


@csrf_exempt
def reproduction_run_view(request, reproduction_id: int):
    """POST：跑一条复现用例（真实 HTTP，白名单外 403）；失败只记 failed，不建 BUG。"""
    from . import benchmarks
    from .models import ReproductionCase
    case = get_object_or_404(ReproductionCase, id=reproduction_id)
    if request.method != "POST":
        return fail("仅支持 POST", status=405)
    data = parse_body(request)
    try:
        result = benchmarks.run_reproduction(case.project, case,
                                             base_url=data.get("base_url"),
                                             user=current_operator(request))
    except ValueError as exc:
        return fail(str(exc), status=400)
    if not result.get("allowed", True):
        return fail(result.get("error") or "目标不在授权白名单内", status=403)
    return ok(result)

