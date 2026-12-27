"""一键生成代码 + 代码版本服务。

规则：生成/编辑/恢复都只新增 CodeVersion；恢复 = 把旧版内容复制为新版（source=restore）。
"""
from __future__ import annotations
from django.db import transaction
from .models import TestCodeArtifact, CodeVersion

# ---- 平台设备/专项标签（驱动生成差异，不改动生成主流程） ----
PAD_TAG = "platform:pad"
_PAD_ALIASES = {PAD_TAG, "pad", "platform:tablet"}
_A11Y_ALIASES = {"a11y", "test-type:a11y", "platform:a11y"}
PAD_VIEWPORT = {"width": 1024, "height": 1366}  # 平板竖屏；iPad Pro 11 为 834×1194，按需替换
A11Y_DEP = "@axe-core/playwright"


def _tag_set(tags) -> set[str]:
    """用例 tags 归一化：兼容 ["a11y"] / "a11y" / [{"name": "a11y"}]，大小写无关。"""
    if not tags:
        return set()
    if isinstance(tags, str):
        tags = [tags]
    out: set[str] = set()
    for raw in tags:
        if isinstance(raw, dict):
            raw = raw.get("name") or raw.get("tag") or raw.get("value") or ""
        text = str(raw).strip().lower()
        if text:
            out.add(text)
    return out


def wants_pad(tags) -> bool:
    """tags 含 platform:pad 时按 Pad 视口生成。"""
    return bool(_tag_set(tags) & _PAD_ALIASES)


def wants_a11y(tags) -> bool:
    """tags 含 a11y / test-type:a11y 时生成 axe 可访问性断言。"""
    return bool(_tag_set(tags) & _A11Y_ALIASES)


def _ts_pad_block() -> str:
    return (
        "// Pad：平板竖屏 1024×1366（iPad Pro 11 为 834×1194，按需替换），移动视口 + 触摸事件\n"
        "test.use({ viewport: { width: 1024, height: 1366 }, isMobile: true, hasTouch: true });\n\n"
    )


def _ts_a11y_header() -> str:
    return (
        "// 可访问性（axe-core）：页面 violations 必须为空；依赖缺失时 test.skip，不假通过。\n"
        "// 等价静态写法：import AxeBuilder from '@axe-core/playwright';\n"
        "// 这里用动态导入（非字面量模块名），依赖缺失才能走到 test.skip，而不是编译期直接报错。\n"
        "const AXE_MODULE = '@axe-core/playwright';\n\n"
        "function a11ySummary(violations: any[]): string {\n"
        "  if (!violations || !violations.length) return '未发现可访问性问题';\n"
        "  return violations\n"
        "    .map((v: any) => `${v.id}(${v.impact ?? 'n/a'}) 影响 ${v.nodes?.length ?? 0} 处: ${v.help ?? ''}`)\n"
        "    .join('; ');\n"
        "}\n\n"
    )


def _ts_a11y_body(*, goto: bool = False) -> str:
    body = (
        "  // 可访问性（axe-core）：violations 非空即失败，摘要随附件输出\n"
        "  let AxeBuilder: any = null;\n"
        "  try {\n"
        "    const axeModule: any = await import(AXE_MODULE);\n"
        "    AxeBuilder = axeModule.default ?? axeModule;\n"
        "  } catch {\n"
        "    AxeBuilder = null;\n"
        "  }\n"
        "  test.skip(!AxeBuilder, '未安装 @axe-core/playwright，可访问性检查跳过（不算通过）');\n"
    )
    if goto:
        body += "  await page.goto(BASE_URL, { timeout: 15000 });\n"
    body += (
        "  const results = await new AxeBuilder({ page }).analyze();\n"
        "  const a11yViolations = results.violations;\n"
        "  console.log(`[a11y] ${a11ySummary(a11yViolations)}`);\n"
        "  await test.info().attach('a11y-violations', {\n"
        "    body: JSON.stringify(a11yViolations, null, 2),\n"
        "    contentType: 'application/json',\n"
        "  });\n"
        "  expect(a11yViolations, a11ySummary(a11yViolations)).toEqual([]);\n"
    )
    return body

def _split_request_params(request_params: dict | None):
    """request_params -> (path_params, query_params, headers, body)。
    path/query 取 example；header/cookie 拼进请求头（cookie 合并为 Cookie 头）；
    body 只在 body_required 时取用 properties 占位值。"""
    rp = request_params or {}
    path_params, query_params, headers, cookies = {}, {}, {}, {}
    for p in rp.get("parameters") or []:
        if not isinstance(p, dict) or not p.get("name"):
            continue
        val = p.get("example")
        if val is None:
            val = 1
        where = p.get("in", "query")
        if where == "path":
            path_params[p["name"]] = val
        elif where == "query":
            query_params[p["name"]] = val
        elif where == "header":
            headers[p["name"]] = str(val)
        elif where == "cookie":
            cookies[p["name"]] = str(val)
    if cookies:
        headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
    body = dict(rp.get("body") or {})
    body["body_required"] = bool(rp.get("body_required"))
    return path_params, query_params, headers, body


def generate_api_test_code(*, case_code: str, title: str, method: str, path: str,
                           expected_status: int = 200, requirement_code: str = "",
                           request_params: dict | None = None,
                           strict_status: bool = True) -> str:
    import json as _json
    import re as _re
    method_any = method.upper() == "ANY"
    if method_any:
        method = "GET"
    trace = f"需求: {requirement_code or '未关联'} | 用例: {case_code}"
    func = "test_" + case_code.lower().replace("-", "_")
    url_path = path
    note = ""
    if request_params:
        path_params, query_params, headers, body = _split_request_params(request_params)
        for name, val in path_params.items():
            url_path = url_path.replace("{" + name + "}", str(val))
        if _re.search(r"\{[^}]+\}", url_path):
            url_path = _re.sub(r"\{[^}]+\}", "1", url_path)
            note = "    # 注：路径参数 {..} 未在 OpenAPI 必填参数中找到，已用 1 占位，按被测数据在代码中调整\n"
        extra = ""
        kwargs = ""
        if query_params:
            extra += f"    params = {_json.dumps(query_params, ensure_ascii=False)}\n"
            kwargs += ", params=params"
        if headers:
            extra += f"    headers = {_json.dumps(headers, ensure_ascii=False)}\n"
            kwargs += ", headers=headers"
        body_props = (body or {}).get("properties") or {}
        if body.get("body_required") and body_props:
            extra += f"    payload = {_json.dumps(body_props, ensure_ascii=False)}\n"
            kwargs += ", json=payload"
    else:
        extra, kwargs = "", ""
    if method_any:
        note = "    # 注：源码未声明 HTTP 方法，按 GET 生成\n" + note
    if strict_status:
        assertion = f"    assert response.status_code == {expected_status}\n"
        note += ""
    else:
        assertion = ("    # 契约未知（源码扫描）：只断言服务端未 5xx，具体状态码补契约后再收紧\n"
                     "    assert response.status_code < 500\n")
    return (
        '"""' + title + "\n追溯: " + trace + '\n由平台一键生成，可在页面编辑，每次保存生成新版本。"""\n'
        "import logging\nimport requests\n\nlogger = logging.getLogger(__name__)\n\n\n"
        f"def {func}(base_url: str) -> None:\n"
        + note + extra +
        f'    response = requests.request("{method.upper()}", f"{{base_url}}{url_path}", timeout=10{kwargs})\n'
        "    logger.info('status=%s', response.status_code)\n"
        + assertion
    )

def generate_api_ts_code(*, case_code: str, title: str, method: str, path: str,
                         expected_status: int = 200, requirement_code: str = "",
                         response_fields: dict | None = None,
                         expect_values: dict | None = None,
                         request_params: dict | None = None,
                         strict_status: bool = True,
                         tags=None) -> str:
    """接口用例 TS 代码：Playwright Test 的 APIRequestContext，与 UI 共用执行服务。
    三层断言（接口调研结论）：状态层（状态码）/ 结构层（JSON 可解析 + 契约字段存在与类型，
    字段来自 OpenAPI 发现结果）/ 语义层（关键字段期望值，生成时给定才断言，不臆造）。
    BASE_URL 由平台执行时经环境变量注入。路径中的 {参数} 优先用 OpenAPI 必填参数的
    example 替换，找不到时以 1 占位（注释标明）；必填 query/header/body 同样带上。
    tags 含 platform:pad 注入平板视口；含 a11y/test-type:a11y 追加 axe 可访问性断言。"""
    import json as _json
    import re as _re
    from urllib.parse import quote as _quote
    trace = f"需求: {requirement_code or '未关联'} | 用例: {case_code}"
    pad = wants_pad(tags)
    a11y = wants_a11y(tags)
    test_title = f"{case_code} {title}" + (" [Pad]" if pad else "")
    test_name = _json.dumps(test_title, ensure_ascii=False)
    url_path = path
    placeholder_note = ""
    options_extra = ""
    if request_params:
        path_params, query_params, headers, body = _split_request_params(request_params)
        for name, val in path_params.items():
            url_path = url_path.replace("{" + name + "}", _quote(str(val), safe=""))
        if _re.search(r"\{[^}]+\}", url_path):
            url_path = _re.sub(r"\{[^}]+\}", "1", url_path)
            placeholder_note = "  // 注：路径参数 {..} 未在 OpenAPI 必填参数中找到，已用 1 占位，按被测数据在代码中调整\n"
        if query_params:
            qs = "&".join(f"{_quote(str(k), safe='')}={_quote(str(v), safe='')}"
                          for k, v in query_params.items())
            url_path = url_path + ("&" if "?" in url_path else "?") + qs
        if headers:
            options_extra += f", headers: {_json.dumps(headers, ensure_ascii=False)}"
        body_props = (body or {}).get("properties") or {}
        if body.get("body_required") and body_props:
            options_extra += f", data: {_json.dumps(body_props, ensure_ascii=False)}"
    else:
        url_path = _re.sub(r"\{[^}]+\}", "1", path)
        placeholder_note = "  // 注：路径参数 {..} 已用 1 占位，按被测数据在代码中调整\n" if url_path != path else ""
    type_map = {"string": "string", "integer": "number", "number": "number", "boolean": "boolean"}
    layer2 = ""
    for key, ftype in (response_fields or {}).items():
        k = _json.dumps(key, ensure_ascii=False)
        layer2 += f"  expect(body, '响应缺少契约字段 {key}').toHaveProperty({_json.dumps(key, ensure_ascii=False)});\n"
        if ftype in type_map:
            layer2 += f"  expect(typeof body[{k}], '字段 {key} 类型应为 {ftype}').toBe('{type_map[ftype]}');\n"
        elif ftype == "array":
            layer2 += f"  expect(Array.isArray(body[{k}]), '字段 {key} 应为数组').toBe(true);\n"
        elif ftype == "object":
            layer2 += f"  expect(typeof body[{k}], '字段 {key} 应为对象').toBe('object');\n"
    layer3 = ""
    for key, val in (expect_values or {}).items():
        layer3 += (f"  expect(body[{_json.dumps(key, ensure_ascii=False)}], "
                   f"'字段 {key} 期望值不符').toEqual({_json.dumps(val, ensure_ascii=False)});\n")
    header_note = ""
    if pad:
        header_note += " * Pad：平板视口 1024×1366 + 触摸事件（见 test.use）。\n"
    if a11y:
        header_note += " * 可访问性：axe-core 扫描，violations 必须为空（依赖缺失时 skip）。\n"
    fixture = "{ request, page }" if a11y else "{ request }"
    return (
        "/**\n * " + title + "\n * 追溯: " + trace + "\n"
        " * 由平台一键生成：Playwright Test 接口用例（三层断言：状态/结构/语义）。\n"
        + header_note +
        " */\n"
        "import { test, expect } from '@playwright/test';\n\n"
        "const BASE_URL = process.env.BASE_URL ?? '';\n\n"
        + (_ts_a11y_header() if a11y else "")
        + (_ts_pad_block() if pad else "") +
        f"test({test_name}, async ({fixture}) => {{\n"
        + placeholder_note +
        f"  const resp = await request.fetch(BASE_URL + {_json.dumps(url_path, ensure_ascii=False)}, "
        f"{{ method: {_json.dumps(method.upper())}{options_extra} }});\n"
        "  // 第一层 · 状态\n"
        + (f"  expect(resp.status(), '状态码不符').toBe({int(expected_status)});\n"
           if strict_status else
           "  // 契约未知（源码扫描）：只断言服务端未 5xx，具体状态码补契约后再收紧\n"
           "  expect(resp.status(), '服务端 5xx').toBeLessThan(500);\n")
        + "  // 第二层 · 结构（响应须为合法 JSON，契约字段须存在且类型正确）\n"
        "  const text = await resp.text();\n"
        "  let body: any = null;\n"
        "  try { body = JSON.parse(text); } catch { body = null; }\n"
        "  expect(body, '响应应为合法 JSON').not.toBeNull();\n"
        + layer2 +
        ("  // 第三层 · 语义（关键字段期望值）\n" + layer3 if layer3 else "")
        + (_ts_a11y_body(goto=True) if a11y else "")
        + "});\n"
    )


def generate_ui_po_code(*, page_name: str, elements: list[dict]) -> str:
    lines = [f'"""页面对象: {page_name}（PO 模式，由元素库生成）"""\nfrom __future__ import annotations\n\n\nclass {page_name}Page:\n    def __init__(self, page):\n        self.page = page\n']
    for el in elements:
        lines.append(f"        self.{el['name']} = page.locator({el['locator']!r})\n")
    return "".join(lines)

def _requirement_code_for(case) -> str:
    link = case.requirement_links.select_related("requirement").first()
    return link.requirement.code if link else ""

def _ts_locator_expr(el: dict) -> str:
    """元素 -> Playwright TS 定位表达式，语义优先（调研结论 A）：
    data-testid -> getByTestId；aria-label -> getByLabel；可见文本 -> getByText；
    都没有时才回退到抓取时的最优定位字符串（CSS/XPath）。"""
    import json as _json
    import re as _re
    candidates = el.get("locators") or []
    by_strategy = {}
    for cand in candidates:
        by_strategy.setdefault(cand.get("strategy", ""), cand.get("value", ""))

    def _attr_value(raw: str, attr: str) -> str:
        m = _re.search(attr + r'="([^"]+)"', raw or "")
        return m.group(1) if m else ""

    if by_strategy.get("data-testid"):
        tid = _attr_value(by_strategy["data-testid"], "data-testid") or by_strategy["data-testid"]
        return f"page.getByTestId({_json.dumps(tid, ensure_ascii=False)})"
    if by_strategy.get("aria-label"):
        label = _attr_value(by_strategy["aria-label"], "aria-label") or by_strategy["aria-label"]
        return f"page.getByLabel({_json.dumps(label, ensure_ascii=False)})"
    if by_strategy.get("text"):
        return f"page.getByText({_json.dumps(by_strategy['text'], ensure_ascii=False)})"
    semantic = (el.get("semantic") or "").strip()
    if semantic and len(semantic) <= 40:
        return f"page.getByText({_json.dumps(semantic, ensure_ascii=False)})"
    return f"page.locator({_json.dumps(el.get('locator', ''), ensure_ascii=False)})"


def generate_ui_ts_code(*, case_code: str, title: str, page_name: str,
                        elements: list[dict], requirement_code: str = "",
                        tags=None) -> str:
    """UI 用例 TS 代码：Playwright Test 规范文件，语义定位优先（getBy* 家族）。

    BASE_URL 由平台执行时经环境变量注入（TS 执行服务），指向被测页面地址。
    每个元素生成一条 toBeVisible 断言——元素定位失效即真实失败、走自动 BUG 流。
    tags 含 platform:pad 注入平板视口；含 a11y/test-type:a11y 追加 axe 可访问性断言。
    """
    import json as _json
    trace = f"需求: {requirement_code or '未关联'} | 用例: {case_code}"
    pad = wants_pad(tags)
    a11y = wants_a11y(tags)
    test_title = f"{case_code} {title}" + (" [Pad]" if pad else "")
    test_name = _json.dumps(test_title, ensure_ascii=False)
    checks = ""
    for el in elements:
        checks += f"  await expect({_ts_locator_expr(el)}).toBeVisible();\n"
    header_note = ""
    if pad:
        header_note += " * Pad：平板视口 1024×1366 + 触摸事件（见 test.use）。\n"
    if a11y:
        header_note += " * 可访问性：axe-core 扫描，violations 必须为空（依赖缺失时 skip）。\n"
    return (
        "/**\n * " + title + "\n * 追溯: " + trace + "\n"
        " * 由平台一键生成：Playwright Test（TypeScript），语义定位优先。\n"
        + header_note +
        " */\n"
        "import { test, expect } from '@playwright/test';\n\n"
        "const BASE_URL = process.env.BASE_URL ?? '';\n\n"
        + (_ts_a11y_header() if a11y else "")
        + (_ts_pad_block() if pad else "") +
        f"test({test_name}, async ({{ page }}) => {{\n"
        "  await page.goto(BASE_URL, { timeout: 15000 });\n"
        "  await expect(page.locator('body')).toBeVisible();\n"
        + checks +
        (_ts_a11y_body() if a11y else "") +
        "});\n"
    )


@transaction.atomic
def generate_for_testcase(case, user=None, method: str = "GET", path: str = "/",
                          expected_status: int = 200, elements: list[dict] | None = None,
                          page_name: str = "Main", language: str = "py",
                          response_fields: dict | None = None,
                          expect_values: dict | None = None,
                          request_params: dict | None = None,
                          strict_status: bool = True) -> TestCodeArtifact:
    kind = case.kind if case.kind in ("api", "ui", "app") else "api"
    if kind == "app":
        content = generate_app_test_code(case_code=case.code, title=case.title,
                                         requirement_code=_requirement_code_for(case))
        from .gate import enforce_generated
        enforce_generated(content, "py")
        artifact, created = TestCodeArtifact.objects.get_or_create(
            testcase=case, defaults={"kind": "app", "file_path": f"generated/app/test_{case.code.lower().replace('-', '_')}.py", "current_version": 0})
        new_no = artifact.current_version + 1
        CodeVersion.objects.create(artifact=artifact, version_no=new_no, content=content,
                                   based_on_testcase_version=case.current_version,
                                   source="ai_generated" if created else "regenerated", created_by=user)
        artifact.current_version = new_no
        artifact.status = "fresh"; artifact.kind = "app"
        artifact.file_path = f"generated/app/test_{case.code.lower().replace('-', '_')}.py"
        artifact.save(update_fields=["current_version", "status", "kind", "file_path", "updated_at"])
        return artifact
    slug = case.code.lower().replace('-', '_')
    lang = "py"
    version = case.versions.filter(version_no=case.current_version).first()
    check = (version.test_data or {}).get("reviewed_check") if version else None
    if check:
        from .reviewed import render_check
        lang = "ts" if language == "ts" else "py"
        content = render_check(case.code, check, lang)
        file_path = f"generated/{kind}/test_{slug}." + ("spec.ts" if lang == "ts" else "py")
    elif kind == "api" and language == "ts":
        content = generate_api_ts_code(case_code=case.code, title=case.title, method=method,
                                       path=path, expected_status=expected_status,
                                       requirement_code=_requirement_code_for(case),
                                       response_fields=response_fields or {},
                                       expect_values=expect_values or {},
                                       request_params=request_params,
                                       strict_status=strict_status,
                                       tags=case.tags)
        file_path = f"generated/api/test_{slug}.spec.ts"
        lang = "ts"
    elif kind == "ui" and language == "ts":
        content = generate_ui_ts_code(case_code=case.code, title=case.title,
                                      page_name=page_name, elements=elements or [],
                                      requirement_code=_requirement_code_for(case),
                                      tags=case.tags)
        file_path = f"generated/ui/test_{slug}.spec.ts"
        lang = "ts"
    elif kind == "ui":
        content = generate_ui_test_code(case_code=case.code, title=case.title,
                                        page_name=page_name, elements=elements or [],
                                        requirement_code=_requirement_code_for(case))
        file_path = f"generated/ui/test_{slug}.py"
    else:
        content = generate_api_test_code(case_code=case.code, title=case.title, method=method,
                                         path=path, expected_status=expected_status,
                                         requirement_code=_requirement_code_for(case),
                                         request_params=request_params,
                                         strict_status=strict_status)
        file_path = f"generated/api/test_{slug}.py"
    from .gate import enforce_generated
    enforce_generated(content, lang)
    artifact, created = TestCodeArtifact.objects.get_or_create(
        testcase=case, defaults={"kind": kind, "file_path": file_path,
                                  "language": lang, "current_version": 0})
    new_no = artifact.current_version + 1
    CodeVersion.objects.create(artifact=artifact, version_no=new_no, content=content,
                               based_on_testcase_version=case.current_version,
                               source="ai_generated" if created else "regenerated",
                               created_by=user)
    artifact.current_version = new_no
    artifact.status = "fresh"
    artifact.kind = kind
    artifact.language = lang
    artifact.file_path = file_path
    artifact.save(update_fields=["current_version", "status", "kind", "language", "file_path", "updated_at"])
    return artifact

@transaction.atomic
def save_code(artifact: TestCodeArtifact, content: str, user=None, change_note: str = "",
              source: str = "manual_edit", restored_from: int | None = None) -> CodeVersion:
    new_no = artifact.current_version + 1
    version = CodeVersion.objects.create(artifact=artifact, version_no=new_no, content=content,
                                         based_on_testcase_version=artifact.testcase.current_version,
                                         source=source, restored_from=restored_from,
                                         change_note=change_note, created_by=user)
    artifact.current_version = new_no
    artifact.status = "fresh"
    artifact.save(update_fields=["current_version", "status", "updated_at"])
    return version

@transaction.atomic
def restore_code(artifact: TestCodeArtifact, version_no: int, user=None) -> CodeVersion:
    target = artifact.versions.get(version_no=version_no)
    return save_code(artifact, target.content, user=user, source="restore",
                     restored_from=version_no, change_note=f"恢复自 v{version_no}")


def generate_ui_test_code(*, case_code: str, title: str, page_name: str,
                          elements: list[dict], requirement_code: str = "") -> str:
    """UI 用例完整代码：PO 页面对象 + Playwright 可执行测试。

    环境缺少 playwright/浏览器时用例自动 skip，不误报为产品 BUG（属环境问题）。
    base_url 由执行器 conftest 注入，指向被测页面地址。
    """
    po = generate_ui_po_code(page_name=page_name, elements=elements).replace("from __future__ import annotations\n", "")
    func = "test_" + case_code.lower().replace("-", "_")
    trace = f"需求: {requirement_code or '未关联'} | 用例: {case_code}"
    checks = ""
    for el in elements:
        checks += f"        playwright_sync.expect(page.locator({el['locator']!r}).first).to_be_visible()\n"
    return (
        '"""' + title + "\n追溯: " + trace + '\n由平台一键生成：PO + Playwright 测试。"""\n'
        "from __future__ import annotations\nimport pytest\n\n"
        "playwright_sync = pytest.importorskip('playwright.sync_api', reason='未安装 playwright，属环境问题')\n\n\n"
        + po +
        "\n\ndef " + func + "(base_url: str) -> None:\n"
        "    with playwright_sync.sync_playwright() as pw:\n"
        "        browser = pw.chromium.launch()\n"
        "        page = browser.new_page()\n"
        "        response = page.goto(base_url, timeout=15000)\n"
        "        assert response is not None and response.ok\n        playwright_sync.expect(page.locator('body')).to_be_visible()\n"
        + checks +
        "        browser.close()\n"
    )


def generate_app_test_code(*, case_code: str, title: str, requirement_code: str = "") -> str:
    """App 用例代码（Appium）：未配置 Appium 服务/设备时自动 skip，属环境问题不误报。"""
    func = "test_" + case_code.lower().replace("-", "_")
    trace = f"需求: {requirement_code or '未关联'} | 用例: {case_code}"
    return (
        '"""' + title + "\n追溯: " + trace + '\n由平台一键生成：Appium App 测试骨架。"""\n'
        "import os\nimport pytest\n\n"
        "webdriver = pytest.importorskip('appium.webdriver', reason='未安装 appium，属环境问题')\n\n\n"
        f"def {func}() -> None:\n"
        "    server = os.environ.get('APPIUM_SERVER', 'http://127.0.0.1:4723')\n"
        "    caps = {'platformName': os.environ.get('APP_PLATFORM', 'Android'),\n"
        "            'appPackage': os.environ.get('APP_PACKAGE', ''),\n"
        "            'appActivity': os.environ.get('APP_ACTIVITY', '')}\n"
        "    driver = webdriver.Remote(server, options=None)\n"
        "    try:\n"
        "        assert driver.session_id\n"
        "    finally:\n"
        "        driver.quit()\n"
    )


# ---------------------------------------------------------------- UI 层探索式测试
# 概念图纸「探索式测试」此前只覆盖接口层（testcases/exploratory.py 发真实 HTTP）。
# 这里补 UI 层：生成 Playwright TS spec —— 随机/边界操作 + 页面错误采集，
# 固定随机种子（LCG）保证同一 seed 的操作序列可复现，失败能回放。
# 安全边界：只操作当前页面元素、跳过危险操作词与外部链接、不主动跨站导航。
UI_EXPLORE_DANGER_WORDS = ("删除", "支付", "退出", "注销", "卸载", "清空",
                           "delete", "remove", "pay", "logout", "sign out",
                           "uninstall", "clear")
UI_EXPLORE_CLICKABLE = ('button, a, [role="button"], input[type="button"], '
                        'input[type="submit"], input[type="reset"]')
UI_EXPLORE_FILLABLE = ('input:not([type="button"]):not([type="submit"]):not([type="reset"])'
                       ':not([type="checkbox"]):not([type="radio"]):not([type="file"])'
                       ':not([type="hidden"]), textarea')
UI_EXPLORE_BOUNDARY_TEXTS = ("", "A" * 512, "<script>alert(1)</script>",
                             "'; DROP TABLE users;--", "😀🚀 中文边界", "-1", "0",
                             "9" * 64, "%00%0d%0a")

_UI_EXPLORE_TS_TEMPLATE = r'''/**
 * 探索式 UI 测试（平台生成）：随机/边界操作 + 页面错误采集
 *
 * 可复现：固定随机种子（LCG），同一 seed 的操作序列一致，失败可回放。
 * 安全边界：只操作当前页面内的元素；跳过危险操作词（删除/支付/退出/注销/卸载/清空）
 * 与外部链接；不主动跨站导航，意外跳转记证据并返回。
 * 环境变量：BASE_URL 覆盖地址；UI_EXPLORE_STRICT=0 宽松（只出证据不判失败）；
 *          UI_EXPLORE_CLICKS 覆盖点击次数；UI_EXPLORE_SEED 覆盖种子。
 */
import { test, expect, type Locator, type Page } from '@playwright/test';

const BASE_URL = process.env.BASE_URL || __BASE_URL_JSON__;
const SEED = Number(process.env.UI_EXPLORE_SEED ?? __SEED__);
const CLICKS = Number(process.env.UI_EXPLORE_CLICKS ?? __CLICKS__);
const STRICT = (process.env.UI_EXPLORE_STRICT ?? '1') !== '0';

// 危险操作词：命中即跳过（中英文常见变体）
const DANGER_WORDS = ['删除', '支付', '退出', '注销', '卸载', '清空',
                      'delete', 'remove', 'pay', 'logout', 'sign out',
                      'uninstall', 'clear'];
const CLICKABLE = 'button, a, [role="button"], input[type="button"], input[type="submit"], input[type="reset"]';
const FILLABLE = 'input:not([type="button"]):not([type="submit"]):not([type="reset"]):not([type="checkbox"]):not([type="radio"]):not([type="file"]):not([type="hidden"]), textarea';
// 边界输入：空 / 超长 / 特殊字符 / 注入样本 / emoji
const BOUNDARY_TEXTS = ['', 'A'.repeat(512), '<script>alert(1)</script>', "'; DROP TABLE users;--",
                        '😀🚀 中文边界', '-1', '0', '9'.repeat(64), '%00%0d%0a'];
const MAX_CLICKS = 50;

// 固定随机种子（线性同余 LCG）：与语言/版本无关，同一 seed 序列一致
function makeRng(seed: number): () => number {
  let state = (seed >>> 0) || 1;
  return (): number => {
    state = (Math.imul(state, 1664525) + 1013904223) >>> 0;
    return state / 4294967296;
  };
}

function originOf(raw: string): string {
  const matched = /^https?:\/\/[^/]+/i.exec(raw || '');
  return matched ? matched[0].toLowerCase() : '';
}

const HOME_ORIGIN = originOf(BASE_URL);

function hasDangerWord(text: string): boolean {
  const lower = (text || '').toLowerCase();
  if (!lower) return false;
  return DANGER_WORDS.some((word) => lower.includes(word));
}

function isExternalLink(href: string, target: string, home: string): boolean {
  const raw = (href || '').trim();
  if (target && target.trim().toLowerCase() === '_blank') return true;
  if (!raw) return false;
  const lower = raw.toLowerCase();
  if (lower.startsWith('mailto:') || lower.startsWith('tel:') || lower.startsWith('javascript:')) return true;
  if (lower.startsWith('//')) return true;
  if (!/^https?:\/\//i.test(lower)) return false;   // 站内相对链接，允许
  return !home || originOf(lower) !== home;          // 绝对链接且不同源 -> 外部
}

function pushCapped(bucket: string[], value: string, limit = 50): void {
  if (bucket.length < limit) bucket.push((value || '').slice(0, 500));
}

interface Evidence {
  seed: number;
  clicks: number;
  fills: number;
  page_errors: string[];
  console_errors: string[];
  request_failures: string[];
  server_errors: string[];
  clicked: string[];
  skipped: string[];
  fill_attempts: { index: number; chars: number }[];
}

interface Candidate {
  locator: Locator;
  label: string;
}

async function readLabel(locator: Locator): Promise<string> {
  const parts: string[] = [];
  const push = (value: string | null | undefined): void => {
    if (value && value.trim()) parts.push(value.trim());
  };
  try { push(await locator.innerText()); } catch { /* 元素可能已分离 */ }
  try { push(await locator.getAttribute('aria-label')); } catch { /* ignore */ }
  try { push(await locator.getAttribute('title')); } catch { /* ignore */ }
  try { push(await locator.inputValue()); } catch { /* 非输入元素 */ }
  return parts.join(' ').slice(0, 120);
}

/** 每轮重新采集：点击可能改变 DOM，不复用旧索引 */
async function collectCandidates(page: Page, evidence: Evidence): Promise<Candidate[]> {
  const found = page.locator(CLICKABLE);
  const total = Math.min(await found.count().catch(() => 0), 200);
  const candidates: Candidate[] = [];
  for (let i = 0; i < total; i += 1) {
    const locator = found.nth(i);
    let visible = false;
    try { visible = await locator.isVisible(); } catch { visible = false; }
    if (!visible) continue;
    let enabled = true;
    try { enabled = await locator.isEnabled(); } catch { enabled = true; }
    if (!enabled) continue;
    const label = await readLabel(locator);
    const href = (await locator.getAttribute('href').catch(() => null)) || '';
    const target = (await locator.getAttribute('target').catch(() => null)) || '';
    if (hasDangerWord(label) || hasDangerWord(href)) {
      pushCapped(evidence.skipped, `危险文本，已跳过：${label || href}`);
      continue;
    }
    if (isExternalLink(href, target, HOME_ORIGIN)) {
      pushCapped(evidence.skipped, `外部链接，已跳过：${href || target}`);
      continue;
    }
    candidates.push({ locator, label: label || (href || '(无文本元素)') });
  }
  return candidates;
}

test(`UI 探索式测试 seed=${SEED} clicks=${CLICKS}`, async ({ page }) => {
  const evidence: Evidence = {
    seed: SEED, clicks: 0, fills: 0,
    page_errors: [], console_errors: [], request_failures: [], server_errors: [],
    clicked: [], skipped: [], fill_attempts: [],
  };
  const clickLimit = Math.max(1, Math.min(CLICKS || 10, MAX_CLICKS));

  // 页面错误采集：未捕获异常 / console error / 请求失败 / 5xx
  page.on('pageerror', (err) => pushCapped(evidence.page_errors, String((err as Error).stack ?? err)));
  page.on('console', (msg) => {
    if (msg.type() === 'error') pushCapped(evidence.console_errors, msg.text());
  });
  page.on('requestfailed', (req) => {
    const reason = req.failure()?.errorText ?? '';
    pushCapped(evidence.request_failures, `${req.method()} ${req.url()} ${reason}`);
  });
  page.on('response', (resp) => {
    if (resp.status() >= 500) pushCapped(evidence.server_errors, `${resp.status()} ${resp.url()}`);
  });

  if (!BASE_URL) test.skip(true, '未提供 BASE_URL：探索式测试必须打到真实页面');

  const rng = makeRng(SEED);
  await page.goto(BASE_URL, { waitUntil: 'load', timeout: 15000 });
  await page.waitForLoadState('networkidle', { timeout: 5000 }).catch(() => undefined);

  // 1) 随机点击可交互元素
  for (let i = 0; i < clickLimit; i += 1) {
    const candidates = await collectCandidates(page, evidence);
    if (!candidates.length) {
      pushCapped(evidence.skipped, '当前页面没有可点击的候选元素');
      break;
    }
    const picked = candidates[Math.floor(rng() * candidates.length)];
    try {
      await picked.locator.click({ timeout: 1500, noWaitAfter: true });
      evidence.clicks += 1;
      pushCapped(evidence.clicked, picked.label);
    } catch (err) {
      pushCapped(evidence.skipped, `点击失败：${picked.label} — ${(err as Error).message}`);
    }
    await page.waitForTimeout(120);
    const nowOrigin = originOf(page.url());
    if (nowOrigin && HOME_ORIGIN && nowOrigin !== HOME_ORIGIN) {
      pushCapped(evidence.skipped, `发生跨站跳转，已返回：${page.url()}`);
      await page.goto(BASE_URL, { waitUntil: 'load', timeout: 10000 }).catch(() => undefined);
    }
  }

  // 2) 边界文本输入（空 / 超长 / 特殊字符）
  const fillables = page.locator(FILLABLE);
  const fillCount = Math.min(await fillables.count().catch(() => 0), 20);
  for (let i = 0; i < fillCount; i += 1) {
    const field = fillables.nth(i);
    let visible = false;
    let editable = false;
    try { visible = await field.isVisible(); } catch { visible = false; }
    try { editable = await field.isEditable(); } catch { editable = false; }
    if (!visible || !editable) continue;
    const text = BOUNDARY_TEXTS[Math.floor(rng() * BOUNDARY_TEXTS.length)];
    try {
      await field.fill(text, { timeout: 1500 });
      evidence.fills += 1;
      evidence.fill_attempts.push({ index: i, chars: text.length });
    } catch (err) {
      pushCapped(evidence.skipped, `输入失败：第 ${i} 个输入框 — ${(err as Error).message}`);
    }
  }

  // 3) 证据与断言
  const summary = `[ui-explore] url=${page.url()} seed=${SEED} clicks=${evidence.clicks} fills=${evidence.fills} `
    + `pageerror=${evidence.page_errors.length} console_error=${evidence.console_errors.length} `
    + `requestfailed=${evidence.request_failures.length} 5xx=${evidence.server_errors.length} `
    + `strict=${STRICT ? 1 : 0}`;
  console.log(summary);
  for (const line of evidence.page_errors) console.log(`[ui-explore] pageerror: ${line}`);
  for (const line of evidence.server_errors) console.log(`[ui-explore] 5xx: ${line}`);
  for (const line of evidence.request_failures) console.log(`[ui-explore] requestfailed: ${line}`);
  await test.info().attach('ui-explore-evidence', {
    body: JSON.stringify(evidence, null, 2),
    contentType: 'application/json',
  });

  if (!STRICT) return;   // 宽松模式：只出证据，不判失败

  expect(evidence.page_errors, `页面存在未捕获异常：${evidence.page_errors[0] ?? ''}`).toEqual([]);
  expect(evidence.server_errors, `出现 5xx 响应：${evidence.server_errors[0] ?? ''}`).toEqual([]);
  expect(evidence.request_failures, `存在失败请求：${evidence.request_failures[0] ?? ''}`).toEqual([]);
});
'''


def ui_explore_danger_words() -> tuple[str, ...]:
    """UI 探索式测试跳过的危险操作词（文档/前端展示用）。"""
    return UI_EXPLORE_DANGER_WORDS


def generate_ui_explore_ts(base_url: str = "http://127.0.0.1:8000",
                           seed: int = 1, clicks: int = 10) -> str:
    """生成 UI 层探索式测试的 Playwright TS spec（固定随机种子，可复现）。

    - 随机点击 button/a/[role=button]/input，跳过危险文本与外部链接；
    - 对输入框灌边界文本（空/超长/特殊字符/注入样本）；
    - 采集 pageerror / console error / requestfailed / 5xx 作为证据（附件）；
    - 结束断言：无 pageerror、无 5xx、无 requestfailed；UI_EXPLORE_STRICT=0 放宽为只出证据。

    base_url 会写进 spec 的默认地址（执行时仍可被 BASE_URL 覆盖）；clicks 限 1~50。
    """
    import json as _json
    try:
        seed_i = int(seed)
    except (TypeError, ValueError):
        seed_i = 1
    try:
        clicks_i = int(clicks)
    except (TypeError, ValueError):
        clicks_i = 10
    clicks_i = max(1, min(clicks_i, 50))
    base = (base_url or "").strip()
    spec = _UI_EXPLORE_TS_TEMPLATE
    spec = spec.replace("__BASE_URL_JSON__", _json.dumps(base, ensure_ascii=False))
    spec = spec.replace("__SEED__", str(seed_i))
    return spec.replace("__CLICKS__", str(clicks_i))
