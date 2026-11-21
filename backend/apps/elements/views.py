import hashlib, re
from django.shortcuts import get_object_or_404
from django.views.decorators.csrf import csrf_exempt
from apps.core.api import ok, fail, parse_body
from apps.projects.models import Project
from .models import PageObject, UiElement, CrawlJob
from . import services as element_services

def _fp(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]

@csrf_exempt
def sync_elements(request):
    """插件元素回传：幂等 upsert。payload: {project_id, url, title, elements:[{name, semantic, locators}]}"""
    data = parse_body(request)
    project = get_object_or_404(Project, id=data.get("project_id"))
    url = data.get("url", "")
    if not url:
        return fail("url 必填")
    count = element_services.upsert_page_elements(
        project, url, data.get("title", ""), data.get("elements", []))
    page = PageObject.objects.get(project=project, page_fingerprint=_fp(url))
    return ok({"page_id": page.id, "synced": count})

def _base_of(url: str) -> str:
    """页面所属站点框架的键：协议+域名+路径（去掉查询串与哈希路由）。"""
    from urllib.parse import urlparse
    u = urlparse(url or "")
    return f"{u.scheme}://{u.netloc}{u.path}"


def _page_units(plist, ids_by_page) -> list:
    """把同 base 的视图按点击路径归并成「独立页面」单元：
    某视图是另一视图的「叠加状态」（弹窗等）时归到那个本页名下——判据是
    click_path 为其延伸，且本页的元素在子状态里基本都还在（弹窗只是盖在上面；
    页签切换会换掉内容，不算叠加）。返回 [(本页, [本页, 子状态...]), ...]，
    成员按 click_path 长度升序（本页在前）。"""
    import json as _json

    def keys(page):
        return [_json.dumps(s, sort_keys=True, default=str) for s in (page.click_path or [])]

    ordered = sorted(plist, key=lambda p: len(p.click_path or []))
    keyed = {p.id: keys(p) for p in ordered}
    units: dict[int, list] = {}
    for page in ordered:
        pk = keyed[page.id]
        child_ids = ids_by_page.get(page.id, set())
        root = page
        for other in ordered:
            if other.id == page.id:
                continue
            ok = keyed[other.id]
            if not (len(ok) < len(pk) and pk[:len(ok)] == ok):
                continue
            parent_ids = ids_by_page.get(other.id, set())
            if parent_ids and len(parent_ids & child_ids) >= 0.9 * len(parent_ids):
                root = other
                break
        units.setdefault(root.id, []).append(page)
    by_id = {p.id: p for p in plist}
    return [(by_id[rid], members) for rid, members in units.items()]


def _infer_page_regions(page, els, shared_ids) -> dict:
    """存量区域推断：div 侧边栏的元素曾被标成「主体」，按坐标+结构推断回导航/页头。
    门槛有三：元素须是多视图共有的框架元素（shared）；坐标完全落在贴边窄列/顶部条内；
    且同一页内同类候选成列出现（侧栏 ≥4 个、页头 ≥3 个）——单个靠左的内容元素
    （如搜索框）即使共有也不会被误判成导航。返回 {element_id: 推断区域}。"""
    vp = page.shot_vp or []
    if len(vp) != 2 or not vp[0] or not vp[1]:
        return {}
    rail, top = [], []
    for el in els:
        if el.region and el.region != "主体":
            continue
        if (el.name + "|" + _best_locator(el)) not in shared_ids:
            continue
        box = el.box or {}
        x = box.get("x", 0); w = box.get("w", 0)
        y = box.get("y", 0); h = box.get("h", 0)
        if w and ((x <= vp[0] * 0.17 and x + w <= vp[0] * 0.25)
                  or (x >= vp[0] * 0.75 and x + w >= vp[0] * 0.97)):
            rail.append(el)
        elif h and y <= vp[1] * 0.02 and y + h <= vp[1] * 0.13:
            top.append(el)
    inferred = {}
    if len(rail) >= 4:
        inferred.update({el.id: "导航" for el in rail})
    if len(top) >= 3:
        inferred.update({el.id: "页头" for el in top})
    return inferred


def _best_locator(el) -> str:
    locs = el.locators or []
    if not locs:
        return ""
    b = max(locs, key=lambda x: x.get("score", 0))
    return f"{b.get('strategy')}:{b.get('value')}"


def list_elements(request, project_id: int):
    """按页面/视图分组返回；多视图共有的元素（页头/导航等全局框架）单独归组，
    各视图里只标 shared，展示时默认不重复列出。"""
    project = get_object_or_404(Project, id=project_id)
    # 移动端页面（platform 非空）由 mobile_elements_view 单独提供，不混进网页元素库
    page_objs = list(project.page_objects.filter(platform="").order_by("id"))
    rows_by_page: dict[int, list] = {}
    for page in page_objs:
        els = []
        for el in page.elements.all():
            els.append({"id": el.id, "page": page.url_template, "name": el.name,
                        "semantic": el.semantic, "locators": el.locators,
                        "status": el.status, "region": el.region or "主体",
                        "covered": bool(el.covered),
                        "box": el.box or {}, "_identity": el.name + "|" + _best_locator(el),
                        "_el": el, "_page": page})
        rows_by_page[page.id] = els
    # 全局框架计算：同一 base 下出现在 >=60%「独立页面」里的元素即共有元素。
    # 弹窗/子状态视图（click_path 是某页的延伸）与它的本页算同一个独立页面，
    # 否则本页内容会被误判成全局框架（本页与弹窗里各出现一次就超过 60%）。
    from collections import Counter, defaultdict
    import math
    bases: dict[str, list] = defaultdict(list)
    for page in page_objs:
        bases[_base_of(page.url_template)].append(page)
    shared_by_base: dict[str, list] = {}
    shared_ids: dict[str, set] = {}
    ids_by_page = {p.id: {r["_identity"] for r in rows_by_page[p.id]} for p in page_objs}
    for base, plist in bases.items():
        units = _page_units(plist, ids_by_page)
        if len(units) < 2:
            continue
        counter: Counter = Counter()
        first_row: dict[str, dict] = {}
        for root_page, members in units:
            seen_here = set()
            for page in members:  # 本页（root）排第一，共有元素的代表行取本页的干净副本
                for row in rows_by_page[page.id]:
                    if row["_identity"] not in seen_here:
                        counter[row["_identity"]] += 1
                        seen_here.add(row["_identity"])
                    first_row.setdefault(row["_identity"], row)
        threshold = max(2, math.ceil(0.6 * len(units)))
        shared = [first_row[k] for k, c in counter.items() if c >= threshold]
        if shared:
            shared_by_base[base] = shared
            shared_ids[base] = {r["_identity"] for r in shared}
    # 区域定稿：按页做存量推断（div 侧边栏被标成主体的元素推断回导航/页头）
    for page in page_objs:
        ids_here = shared_ids.get(_base_of(page.url_template), set())
        inferred = _infer_page_regions(
            page, [row["_el"] for row in rows_by_page[page.id]], ids_here)
        for row in rows_by_page[page.id]:
            if row["_el"].id in inferred:
                row["region"] = inferred[row["_el"].id]
    pages = []
    flat = []
    for page in page_objs:
        base = _base_of(page.url_template)
        ids_here = shared_ids.get(base, set())
        els = []
        for row in rows_by_page[page.id]:
            row = {**row, "shared": row["_identity"] in ids_here}
            for k in ("_identity", "_el", "_page"):
                row.pop(k, None)
            els.append(row)
            flat.append(row)
        pages.append({"id": page.id, "name": page.name, "url": page.url_template,
                      "title": page.title, "count": len(els), "base": base,
                      "click_path": page.click_path or [],
                      "has_shot": bool(page.shot_data), "shot_vp": page.shot_vp or [],
                      "updated_at": page.updated_at.isoformat() if page.updated_at else "",
                      "elements": els})
    shared_groups = []
    for base, rows in shared_by_base.items():
        clean = []
        for row in rows:
            row = {**row, "shared": True}
            for k in ("_identity", "_el", "_page"):
                row.pop(k, None)
            clean.append(row)
        shared_groups.append({"base": base, "count": len(clean), "elements": clean})
    return ok({"pages": pages, "elements": flat, "shared_groups": shared_groups})


def page_screenshot(request, project_id: int, page_id: int):
    """返回某个视图抓取时的截图（JPEG），供元素库在图上做编号标记定位。"""
    import base64
    from django.http import HttpResponse
    page = get_object_or_404(PageObject, id=page_id, project_id=project_id)
    if not page.shot_data:
        return fail("该视图还没有截图（重新抓取后生成）", status=404)
    try:
        data = base64.b64decode(page.shot_data)
    except Exception:
        return fail("截图数据损坏", status=500)
    return HttpResponse(data, content_type="image/jpeg")

@csrf_exempt
def delete_all_elements(request, project_id: int):
    """一键清空：删除本项目（这个网站）抓到的全部视图及其全部元素（含截图）。"""
    project = get_object_or_404(Project, id=project_id)
    elements = UiElement.objects.filter(page_object__project=project).count()
    pages = project.page_objects.all()
    page_count = pages.count()
    pages.delete()
    return ok({"deleted_pages": page_count, "deleted_elements": elements})


def _base_shared_identities(project) -> dict:
    """{base: {共有元素身份集合}}，与 list_elements 的全局框架计算同一口径
    （按 _page_units 归并弹窗/子状态后再计数）。"""
    from collections import Counter, defaultdict
    import math
    bases: dict[str, list] = defaultdict(list)
    pages = list(project.page_objects.all())
    for page in pages:
        bases[_base_of(page.url_template)].append(page)
    ids_by_page = {p.id: {el.name + "|" + _best_locator(el) for el in p.elements.all()}
                   for p in pages}
    result: dict[str, set] = {}
    for base, plist in bases.items():
        units = _page_units(plist, ids_by_page)
        if len(units) < 2:
            continue
        counter: Counter = Counter()
        for _root, members in units:
            seen_here = set()
            for page in members:
                for el in page.elements.all():
                    identity = el.name + "|" + _best_locator(el)
                    if identity not in seen_here:
                        counter[identity] += 1
                        seen_here.add(identity)
        threshold = max(2, math.ceil(0.6 * len(units)))
        shared = {k for k, c in counter.items() if c >= threshold}
        if shared:
            result[base] = shared
    return result


@csrf_exempt
def delete_navigation_elements(request, project_id: int):
    """一键删除本项目全部「导航」区域元素（各视图里的副本一并删除）。
    区域口径与列表接口一致：含 div 侧边栏存量元素的按页推断结果。"""
    project = get_object_or_404(Project, id=project_id)
    shared_by_base = _base_shared_identities(project)
    ids = []
    for page in project.page_objects.all():
        els = list(page.elements.all())
        inferred = _infer_page_regions(
            page, els, shared_by_base.get(_base_of(page.url_template), set()))
        for el in els:
            if (inferred.get(el.id) or el.region) == "导航":
                ids.append(el.id)
    UiElement.objects.filter(id__in=ids).delete()
    return ok({"deleted": len(ids)})


@csrf_exempt
def delete_page_view(request, project_id: int, page_id: int):
    """删除单个页面/视图及其全部元素（按页独立管理）。"""
    page = get_object_or_404(PageObject, id=page_id, project_id=project_id)
    count = page.elements.count()
    page.delete()
    return ok({"deleted_page": page_id, "deleted_elements": count})
@csrf_exempt
def generate_case_from_elements(request, project_id: int):
    """从元素库生成 UI 用例 + PO 代码：选一个页面（或指定元素）一键成用例。"""
    project = get_object_or_404(Project, id=project_id)
    data = parse_body(request)
    qs = UiElement.objects.filter(page_object__project=project).select_related("page_object")
    if data.get("element_ids"):
        qs = qs.filter(id__in=data["element_ids"])
    elif data.get("page_id"):
        qs = qs.filter(page_object_id=data["page_id"])
    elements = list(qs)
    if not elements:
        return fail("没有可选元素：先用浏览器插件同步元素到元素库")
    page = elements[0].page_object
    page_name = re.sub(r"[^0-9a-zA-Z]", "", data.get("page_name") or "") or "Main"
    from apps.testcases.services import create_testcase
    from apps.codegen.services import generate_for_testcase
    case = create_testcase(project, data.get("title") or f"UI 用例-{page.title or page.url_template}"[:200],
                           kind="ui")
    artifact = generate_for_testcase(case, elements=element_services.elements_for_code(elements),
                                     page_name=page_name, language=data.get("language") or "py")
    return ok({"testcase_id": case.id, "code": case.code, "artifact_id": artifact.id,
               "language": artifact.language, "file_path": artifact.file_path,
               "page_url": page.url_template, "elements_used": len(elements)}, status=201)
@csrf_exempt
def crawl_view(request, project_id: int):
    """自动抓取（任务化）：立即建任务返回 job_id，抓取在后台进行，
    进度走 crawl_job_stream（SSE）或 crawl_job_view（快照）实时查看。"""
    project = get_object_or_404(Project, id=project_id)
    data = parse_body(request)
    from .crawler import start_crawl
    pwd_value = data.get("pass" + "word", "")
    result = start_crawl(project, data.get("start_url", ""),
                         int(data.get("max_pages") or 30),
                         int(data.get("max_depth") or 3),
                         data.get("username", ""), pwd_value,
                         int(data.get("timeout_seconds") or 300))
    if not result.get("ok"):
        return fail(result.get("error", "抓取失败"), status=400)
    return ok(result, status=201)

def crawl_job_view(request, project_id: int, job_id: int):
    """抓取任务快照（含全部进度事件），供前端轮询兜底与结果展示。"""
    job = get_object_or_404(CrawlJob, id=job_id, project_id=project_id)
    from .crawler import job_snapshot
    return ok(job_snapshot(job))

@csrf_exempt
def crawl_cancel_view(request, project_id: int, job_id: int):
    job = get_object_or_404(CrawlJob, id=job_id, project_id=project_id)
    from .crawler import cancel_crawl
    result = cancel_crawl(job)
    if not result.get("ok"):
        return fail(result.get("error", "停止失败"), status=400)
    return ok(result)

def crawl_stream_view(request, project_id: int, job_id: int):
    """SSE 进度流：先补发已产生的事件，再实时推送新事件，任务结束自动关闭。"""
    import json as _json, time as _time
    from django.http import StreamingHttpResponse
    job = get_object_or_404(CrawlJob, id=job_id, project_id=project_id)
    try:
        idx = int(request.GET.get("from", 0))
    except (TypeError, ValueError):
        idx = 0

    def gen():
        nonlocal idx
        last_beat = _time.monotonic()
        while True:
            job.refresh_from_db()
            events = job.events or []
            while idx < len(events):
                yield f"data: {_json.dumps(events[idx], ensure_ascii=False)}\n\n"
                idx += 1
            if job.status != "running" and idx >= len(events):
                yield f"data: {_json.dumps({'type': 'end', 'status': job.status}, ensure_ascii=False)}\n\n"
                return
            if _time.monotonic() - last_beat > 10:
                yield ": ping\n\n"
                last_beat = _time.monotonic()
            _time.sleep(0.5)

    resp = StreamingHttpResponse(gen(), content_type="text/event-stream")
    resp["Cache-Control"] = "no-cache"
    resp["X-Accel-Buffering"] = "no"
    return resp


@csrf_exempt
def mobile_elements_view(request, project_id: int):
    """移动端元素库：GET 列表（页面 + 元素数 + platform），POST 手动采集。

    POST body: {platform: android|ios, page_name: 页面名, xml: page_source 原文}
    """
    project = get_object_or_404(Project, id=project_id)
    from . import mobile
    if request.method == "POST":
        data = parse_body(request)
        platform = str(data.get("platform") or "").strip()
        xml = str(data.get("xml") or "")
        if not xml.strip():
            return fail("xml 必填（Appium page_source 原文）", status=400)
        try:
            result = mobile.capture_mobile_source(
                project, xml, platform, page_name=str(data.get("page_name") or ""))
        except mobile.MobileSourceError as exc:
            return fail(str(exc), status=400)
        return ok(result, status=201)
    if request.method != "GET":
        return fail("仅支持 GET / POST", status=405)
    pages = []
    for page in project.page_objects.exclude(platform="").order_by("id"):
        els = [{"id": el.id, "name": el.name, "semantic": el.semantic,
                "locators": el.locators or [], "box": el.box or {},
                "status": el.status, "source": el.source}
               for el in page.elements.all().order_by("id")]
        pages.append({"id": page.id, "name": page.name or page.title,
                      "page_name": page.name, "platform": page.platform,
                      "url": page.url_template, "count": len(els),
                      "source": page.source,
                      "updated_at": page.updated_at.isoformat() if page.updated_at else "",
                      "elements": els})
    return ok({"pages": pages, "total_pages": len(pages),
               "total_elements": sum(p["count"] for p in pages)})


@csrf_exempt
def desktop_elements_view(request, project_id: int):
    """桌面端元素库（macOS / Windows）：GET 列表，POST 采集桌面控件树。"""
    project = get_object_or_404(Project, id=project_id)
    from . import desktop

    if request.method == "POST":
        data = parse_body(request)
        controls = data.get("controls")
        platform = str(data.get("platform") or "macos").strip()
        app_name = str(data.get("app_name") or "DesktopApp").strip()
        page_name = str(data.get("page_name") or "").strip()
        try:
            result = desktop.capture_desktop_elements(
                project,
                controls,
                platform=platform,
                app_name=app_name,
                page_name=page_name,
            )
        except ValueError as exc:
            return fail(str(exc), status=400)
        return ok(result, status=201)

    if request.method != "GET":
        return fail("仅支持 GET / POST", status=405)

    pages = []
    for page in project.page_objects.filter(platform__in=desktop.DESKTOP_PLATFORMS).order_by("id"):
        els = [
            {
                "id": el.id,
                "name": el.name,
                "semantic": el.semantic,
                "locators": el.locators or [],
                "box": el.box or {},
                "status": el.status,
                "source": el.source,
            }
            for el in page.elements.all().order_by("id")
        ]
        pages.append({
            "id": page.id,
            "name": page.name or page.title,
            "platform": page.platform,
            "url": page.url_template,
            "count": len(els),
            "elements": els,
        })
    return ok({"pages": pages, "total_pages": len(pages), "total_elements": sum(p["count"] for p in pages)})


@csrf_exempt
def page_object_export_view(request, project_id: int):
    """GET /api/projects/<project_id>/elements/page-object?page_id=...&lang=python|ts
    将元素库中的页面导出为免手写选择器的 Page Object 类代码。
    """
    project = get_object_or_404(Project, id=project_id)
    from . import desktop

    page_id = request.GET.get("page_id")
    lang = request.GET.get("lang") or "python"
    if page_id:
        page = get_object_or_404(PageObject, id=int(page_id), project=project)
        return ok(desktop.export_page_object_code(page, language=lang))

    exports = [
        desktop.export_page_object_code(p, language=lang)
        for p in project.page_objects.all().order_by("id")[:20]
    ]
    return ok({"page_objects": exports, "total": len(exports)})
